"""Tenant-scoped bitemporal evidence indexes and independent source-notice replay positions."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable

from eaief.kernel.canonical import digest
from eaief.kernel.clock import as_utc
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError
from eaief.model import Event, Evidence, JsonObject

from .storage import SecurityStore, SecurityUnit, UnitOfWork, transaction

ENTITY_CANDIDATES = "gate-entity-candidate"


def micros(instant: datetime) -> int:
    """Represent an aware instant exactly, including timestamps before the Unix epoch."""
    return (as_utc(instant) - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)


def claim_key(subjects: tuple[str, ...], predicate: str) -> str:
    """Address a set of exact subject identifiers and a predicate without collation or length limits."""
    return digest([[*sorted(set(subjects))], predicate])


@dataclass(frozen=True)
class PendingNotice:
    """The next event in an object's stream and the consumer's present withholding control."""

    event: Event
    sequence: int
    withheld: bool


@dataclass(frozen=True)
class EvidenceHit:
    """One indexed original revision and the current standing of its object."""

    identifier: str
    withheld: bool


class CatalogueData(Protocol):
    async def generation(self) -> int | None: ...
    async def record_time(self, physical: datetime) -> datetime: ...
    async def entries(
        self, kind: str, key: str | None, known: datetime
    ) -> tuple[JsonObject, ...]: ...
    async def enter(
        self, kind: str, key: str, identifier: str, recorded: datetime, document: JsonObject
    ) -> None: ...
    async def binding(self, key: str) -> JsonObject | None: ...
    async def add_binding(self, key: str, declaration: JsonObject) -> None: ...
    async def pending(self, key: str, limit: int) -> tuple[PendingNotice, ...]: ...
    async def advance(self, key: str, notice: PendingNotice, withheld: bool) -> None: ...
    async def open_evidence(self, key: str, object_id: str) -> tuple[str, ...]: ...
    async def add_evidence(self, key: str, evidence: Evidence) -> None: ...
    async def close_evidence(self, key: str, identifier: str, at: datetime) -> None: ...
    async def open_for(self, identifier: str) -> tuple[str, str] | None: ...
    async def witness_binding(self, identifier: str) -> JsonObject | None: ...
    async def witness_hit(self, identifier: str) -> EvidenceHit: ...
    async def claim_candidates(
        self, subjects: tuple[str, ...], predicate: str, known: datetime
    ) -> tuple[str, ...]: ...
    async def witness_batch(self, after: str, limit: int) -> tuple[str, ...]: ...
    async def entry_exists(self, kind: str, key: str, identifier: str) -> bool: ...
    async def overlapping(
        self,
        subjects: tuple[str, ...] | None,
        predicate: str,
        start: datetime,
        end: datetime | None,
        known: datetime,
    ) -> tuple[str, ...]: ...
    async def applicable(
        self, subjects: tuple[str, ...] | None, predicate: str, at: datetime, known: datetime
    ) -> tuple[EvidenceHit, ...]: ...


@runtime_checkable
class _CatalogueUnit(Protocol):
    async def catalogue_data(self) -> CatalogueData: ...


async def catalogue_data(unit: UnitOfWork) -> CatalogueData:
    """Require the catalogue storage capability inside the caller's unit of work."""
    if not isinstance(unit, _CatalogueUnit):
        raise ConfigurationError("This store does not provide catalogue storage.")
    return await unit.catalogue_data()


@runtime_checkable
class _CatalogueSnapshots(Protocol):
    def catalogue_snapshot(
        self, ctx: RequestContext
    ) -> AbstractAsyncContextManager[SecurityUnit]: ...


def catalogue_snapshot(
    store: SecurityStore, ctx: RequestContext
) -> AbstractAsyncContextManager[SecurityUnit]:
    """Use the store's bounded snapshot admission when available."""
    if isinstance(store, _CatalogueSnapshots):
        return store.catalogue_snapshot(ctx)
    return transaction(store, ctx)
