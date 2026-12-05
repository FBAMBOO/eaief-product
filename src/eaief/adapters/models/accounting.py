"""Calculate dated per-token charges from the counts observed for a call."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import MAX_EMAX, MIN_EMIN, Decimal, Inexact, localcontext
from types import MappingProxyType
from typing import Literal

from eaief.kernel.errors import ConfigurationError
from eaief.model import JsonObject, TokenUsage


@dataclass(frozen=True, slots=True)
class TokenPrice:
    """One model's configured prices, in currency units per token, from an inclusive date."""

    model: str
    effective: date
    currency: str
    rates: Mapping[str, Decimal]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.model, str)
            or not self.model.strip()
            or type(self.effective) is not date
            or not isinstance(self.currency, str)
            or len(self.currency) != 3
            or not self.currency.isascii()
            or not self.currency.isalpha()
            or self.currency != self.currency.upper()
            or not self.rates
        ):
            raise ConfigurationError("A dated model price requires a currency and named rates.")
        for unit, rate in self.rates.items():
            if (
                not isinstance(unit, str)
                or not unit.strip()
                or not isinstance(rate, Decimal)
                or not rate.is_finite()
                or rate < 0
            ):
                raise ConfigurationError("Supply finite, nonnegative decimal token rates.")
        object.__setattr__(self, "rates", MappingProxyType(dict(self.rates)))


@dataclass(frozen=True, slots=True)
class CallCost:
    """A charge in exact decimal currency units, or an explicitly unknown amount."""

    basis: Literal["actual", "estimated", "unknown"]
    amount: Decimal | None
    currency: str | None
    effective: date | None

    def __post_init__(self) -> None:
        if (
            self.basis not in ("actual", "estimated", "unknown")
            or (self.basis == "unknown") != (self.amount is None)
            or (self.currency is None) != (self.effective is None)
            or (
                self.amount is not None
                and (
                    self.currency is None
                    or not isinstance(self.amount, Decimal)
                    or not self.amount.is_finite()
                    or self.amount < 0
                )
            )
        ):
            raise ConfigurationError(
                "A known charge requires an amount, currency and effective date."
            )

    def as_json(self) -> JsonObject:
        """Preserve decimal digits and the applicable tariff date on the wire."""
        return JsonObject(
            {
                "basis": self.basis,
                "amount": None if self.amount is None else str(self.amount),
                "currency": self.currency,
                "effective": self.effective.isoformat() if self.effective else None,
            }
        )


class PriceTable:
    """Select a unique effective price by configured model and calculate its named counts."""

    def __init__(self, prices: Sequence[TokenPrice]) -> None:
        rows = {(row.model, row.effective): row for row in prices}
        if len(rows) != len(prices):
            raise ConfigurationError("Each model and effective price date must be unique.")
        self._rows = tuple(sorted(rows.values(), key=lambda row: row.effective, reverse=True))

    def charge(
        self, model: str, on: date, counts: Mapping[str, TokenUsage], *, unreported_attempt: bool
    ) -> CallCost:
        """Return unknown when a potentially billed attempt or any required count is unobserved."""
        row = next((r for r in self._rows if r.model == model and r.effective <= on), None)
        if row is None:
            return CallCost("unknown", None, None, None)
        unknown = CallCost("unknown", None, row.currency, row.effective)
        if unreported_attempt:
            return unknown
        charges = []
        estimated = False
        for name, rate in row.rates.items():
            usage = counts.get(name)
            if usage is None or usage.count is None:
                return unknown
            charges.append((rate, usage.count))
            estimated |= usage.basis == "estimated"
        # The smallest rate exponent sets the fractional precision. Count digits and
        # the number of terms bound carry into the integer part of the exact sum.
        low = min(rate.adjusted() - len(rate.as_tuple().digits) + 1 for rate, _ in charges)
        high = max(rate.adjusted() + len(str(count)) for rate, count in charges)
        with localcontext() as arithmetic:
            arithmetic.prec = max(1, high - low + len(str(len(charges))) + 1)
            arithmetic.Emax = MAX_EMAX
            arithmetic.Emin = MIN_EMIN
            arithmetic.traps[Inexact] = True
            amount = sum((rate * count for rate, count in charges), start=Decimal(0))
        return CallCost("estimated" if estimated else "actual", amount, row.currency, row.effective)
