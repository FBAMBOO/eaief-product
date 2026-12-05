"""Independent examples of dated prices and exact, qualified token costs."""

from datetime import date
from decimal import Decimal, localcontext

import pytest

from eaief.adapters.models.accounting import CallCost, PriceTable, TokenPrice
from eaief.kernel.errors import ConfigurationError
from eaief.model import TokenUsage

pytestmark = [pytest.mark.unit, pytest.mark.ac("WP08-A4"), pytest.mark.case("model-prices")]
MODEL = "workshop/unchanged"
START = date(2025, 1, 1)
LATER = date(2025, 3, 1)
COUNTS = {
    "input": TokenUsage(basis="actual", count=3),
    "output": TokenUsage(basis="actual", count=2),
}


def price(at=START, **rates):
    return TokenPrice(MODEL, at, "EUR", {key: Decimal(value) for key, value in rates.items()})


def test_exact_token_cost_has_an_effective_date_and_preserves_the_count_basis():
    early = price(input="0.012345678901234567890123456789", output="0.01")
    later = price(LATER, input="0.2", output="0.1")
    table = PriceTable([later, early])
    with localcontext() as context:
        context.prec = 2
        assert table.charge(MODEL, START, COUNTS, unreported_attempt=False).as_json().unpack() == {
            "amount": "0.057037036703703703670370370367",
            "currency": "EUR",
            "basis": "actual",
            "effective": "2025-01-01",
        }
        approx = COUNTS | {"input": TokenUsage(basis="estimated", count=3, estimator="byte-bound")}
        assert table.charge(MODEL, LATER, approx, unreported_attempt=False) == CallCost(
            "estimated", Decimal("0.8"), "EUR", LATER
        )
    with pytest.raises(ConfigurationError):
        PriceTable([early, early])


def test_a_missing_count_price_or_possibly_billed_attempt_has_unknown_cost():
    table = PriceTable([price(input="0.1", output="0.2")])
    for selected, measured, counts, incomplete in [
        ("another-model", START, COUNTS, False),
        (MODEL, date(2024, 12, 31), COUNTS, False),
        (MODEL, START, {"output": COUNTS["output"]}, False),
        (MODEL, START, COUNTS | {"output": TokenUsage(basis="unknown", count=None)}, False),
        (MODEL, START, COUNTS, True),
    ]:
        unknown = table.charge(selected, measured, counts, unreported_attempt=incomplete)
        assert unknown.basis == "unknown" and unknown.as_json().unpack()["amount"] is None
        assert table.charge(MODEL, START, COUNTS, unreported_attempt=False) == CallCost(
            "actual", Decimal("0.7"), "EUR", START
        )
    zero = {key: TokenUsage(basis="actual", count=0) for key in COUNTS}
    actual = table.charge(MODEL, START, zero, unreported_attempt=False)
    assert actual.basis == "actual" and actual.amount == Decimal("0")


def test_configuration_requires_exact_nonnegative_finite_rates_and_freezes_the_table():
    for bad in (1.25, Decimal("-1"), Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(ConfigurationError):
            TokenPrice(MODEL, START, "EUR", {"input": bad})
    for currency, rates in [
        ("eur", {"input": Decimal(1)}),
        ("EU", {}),
        ("EUR", {}),
        ("EUR", {"": Decimal(1)}),
    ]:
        with pytest.raises(ConfigurationError):
            TokenPrice(MODEL, START, currency, rates)
    rates = {"input": Decimal("0.3")}
    table = PriceTable([TokenPrice(MODEL, START, "EUR", rates)])
    rates["input"] = Decimal("0.8")
    assert table.charge(MODEL, START, COUNTS, unreported_attempt=False).amount == Decimal("0.9")
    for args in [
        ("unknown", Decimal("0"), "EUR", START),
        ("actual", None, "EUR", START),
        ("actual", Decimal("0"), None, START),
        ("actual", 1.0, "EUR", START),
        ("actual", Decimal("NaN"), "EUR", START),
        ("actual", Decimal("-1"), "EUR", START),
        ("unsupported", Decimal("1"), "EUR", START),
    ]:
        with pytest.raises(ConfigurationError):
            CallCost(*args)
