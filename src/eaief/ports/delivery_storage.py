"""Append decisions and query the immutable evidence and claim indexes in one tenant."""

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError
from eaief.kernel.refs import Ref
from eaief.model import BlankOutputDelivery, Delivery
from eaief.model.verification import Outcome

from .storage import UnitOfWork

Decision = Delivery | BlankOutputDelivery
Role = Literal["package", "witness", "context", "observation", "source_object"]


@dataclass(frozen=True)
class Dependency:
    role: Role
    parent: Ref
    claim_id: str = ""


@dataclass(frozen=True)
class StoredClaim:
    claim: Ref
    assessment: Ref
    outcome: Outcome
    material: bool
    present: bool


class DeliveryData(Protocol):
    async def get(self, reference: Ref) -> Decision: ...
    async def request(self, key: str) -> Decision | None: ...
    async def versions(self, task: Ref) -> tuple[Ref, ...]: ...
    async def head(self, task: Ref) -> Ref | None: ...
    async def dependents(self, parent: Ref, role: Role) -> tuple[Ref, ...]: ...
    async def witnesses(self, decision: Ref, present: frozenset[str]) -> frozenset[Ref]: ...
    async def claims(self, decision: Ref) -> tuple[StoredClaim, ...]: ...
    async def append(
        self,
        row: Decision,
        key: str,
        dependencies: frozenset[Dependency],
        claims: tuple[StoredClaim, ...],
    ) -> None: ...


@runtime_checkable
class _DeliveryUnit(Protocol):
    async def delivery_data(self) -> DeliveryData: ...


async def delivery_data(unit: UnitOfWork) -> DeliveryData:
    if not isinstance(unit, _DeliveryUnit):
        raise ConfigurationError("Delivery storage is unavailable.")
    return await unit.delivery_data()
