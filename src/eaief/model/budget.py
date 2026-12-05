"""Exact wire quantities for reservations, observations and enrichment accounting."""

from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from eaief.kernel.errors import InvalidValue

from .base import Count, Text, Value

Dimension = Literal["tokens", "calls", "bytes", "seconds", "cost"]
Level = Literal["stage", "task", "tenant"]
Basis = Literal["actual", "estimated", "unknown"]
DecimalText = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)(\.[0-9]+)?$")]
Amount = Count | DecimalText


class BudgetQuantity(Value):
    """An integer counter or an exact decimal string in a named currency."""

    dimension: Dimension
    unit: Text
    value: Amount

    @field_validator("value")
    @classmethod
    def _canonical_amount(cls, value: Amount) -> Amount:
        if isinstance(value, str) and "." in value:
            return value.rstrip("0").rstrip(".")
        return value

    @model_validator(mode="after")
    def _unit(self) -> Self:
        if self.dimension == "cost":
            if not isinstance(self.value, str) or not (
                len(self.unit) == 3
                and self.unit.isascii()
                and self.unit.isalpha()
                and self.unit.isupper()
            ):
                raise InvalidValue("Cost needs decimal text and a three-letter currency.")
        elif type(self.value) is not int or self.unit != self.dimension:
            raise InvalidValue("A counter needs a whole number in its declared unit.")
        return self

    def decimal(self) -> Decimal:
        """Return the exact amount without converting through a binary float."""
        return Decimal(self.value)


class BudgetSpend(Value):
    """The charged quantity, including the reserved bound booked for unknown usage."""

    booked: BudgetQuantity
    basis: Basis


class BudgetObservation(Value):
    """Known usage carries a quantity. Unknown usage carries no measured value."""

    basis: Basis
    quantity: BudgetQuantity | None = None

    @model_validator(mode="after")
    def _known(self) -> Self:
        if (self.basis == "unknown") != (self.quantity is None):
            raise InvalidValue("The usage label must agree with the presence of a quantity.")
        return self
