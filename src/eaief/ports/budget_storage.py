"""Budget projections participating in the caller's tenant writer transaction."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError
from eaief.model import Budget, Reservation

from .storage import UnitOfWork


@dataclass(frozen=True)
class Account:
    """An immutable policy with a versioned snapshot of its exact counters."""

    budget: Budget
    held: Decimal
    spent: Decimal
    overrun: bool
    version: int


class BudgetData(Protocol):
    async def create(self, budget: Budget, task: str, stage: str) -> None: ...
    async def revise(self, budget: Budget) -> None: ...
    async def started(self, task: str, stage: str, dimension: str) -> bool: ...
    async def accounts(self, task: str, stage: str, dimension: str) -> tuple[Account, ...]: ...
    async def account(self, identifier: str) -> Account: ...
    async def update(
        self, before: Account, held: Decimal, spent: Decimal, overrun: bool
    ) -> None: ...
    async def current(self, identifier: str) -> Reservation: ...
    async def save(self, reservation: Reservation) -> None: ...
    async def due(self, now: datetime, *, limit: int | None = None) -> tuple[str, ...]: ...


@runtime_checkable
class _BudgetUnit(Protocol):
    async def budget_data(self) -> BudgetData: ...


async def budget_data(unit: UnitOfWork) -> BudgetData:
    """Require the storage capability on this transaction."""
    if not isinstance(unit, _BudgetUnit):
        raise ConfigurationError("The store does not provide budget accounting.")
    return await unit.budget_data()
