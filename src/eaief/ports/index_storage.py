"""Transaction-local projection used by the governed Index port."""

from collections.abc import AsyncIterator, Iterator
from contextlib import (
    AbstractAsyncContextManager,
    AbstractContextManager,
    asynccontextmanager,
    contextmanager,
)
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue, StorageError
from eaief.kernel.refs import Ref
from eaief.model import IndexEntry, IndexHit, SearchQuery
from eaief.model.information import LifecycleStatus
from eaief.model.object_access import Audience

from .catalogue_storage import CatalogueData, catalogue_data
from .source_storage import SourceData, source_data
from .storage import SecurityStore, SecurityUnit, UnitOfWork

_query_deadline: ContextVar[float | None] = ContextVar("retrieval_deadline", default=None)


@contextmanager
def query_budget(deadline: float) -> Iterator[None]:
    """Carry the plan's absolute monotonic deadline through plugin and native index calls."""
    outer = _query_deadline.get()
    token = _query_deadline.set(deadline if outer is None else min(outer, deadline))
    try:
        yield
    finally:
        _query_deadline.reset(token)


def plan_deadline() -> float | None:
    """Return the tightest enclosing retrieval budget, in monotonic seconds."""
    return _query_deadline.get()


def validate_query(query: SearchQuery) -> None:
    """Refuse unsupported scope even when a requested native method is unavailable."""
    if query.as_of is None:
        raise InvalidValue("Index queries require an explicit as_of instant.")
    for predicate in query.filters:
        if (
            predicate.field != "lifecycle_status"
            or predicate.operator not in ("eq", "ne")
            or predicate.operand not in tuple(s.value for s in LifecycleStatus)
        ):
            raise InvalidValue("Unsupported retrieval filter.")


@dataclass(frozen=True)
class IndexState:
    """A snapshot of the published generation and its write version."""

    generation: str = "initial"
    version: int = 0
    sequence: int = 0


SegmentStamp = tuple[str | None, int | None, bytes | None]


class IndexData(Protocol):
    """Access the current tenant's segments inside one transaction."""

    def verified(self, refs: tuple[Ref, ...] | None) -> AbstractContextManager[None]: ...
    async def candidates(
        self, view: Audience, query: SearchQuery, cap: int
    ) -> tuple[tuple[Ref, str], ...]: ...
    def bounded_read(self, deadline: float) -> AbstractAsyncContextManager[None]: ...
    async def refresh_statistics(self) -> None: ...
    async def state(self) -> IndexState: ...
    async def segment_stamp(
        self, generation: str, ref: Ref, locator: str, *, vector: bool
    ) -> SegmentStamp | None: ...
    async def publish(self, prior: IndexState, generation: str, consumed: int = 0) -> None: ...
    async def put(self, generation: str, entry: IndexEntry) -> bool: ...
    async def remove_object(self, generation: str, identifier: str) -> None: ...
    async def remove(self, generation: str, ref: Ref) -> bool: ...
    async def discard(self, generation: str) -> None: ...
    async def vector_available(self) -> bool: ...
    async def vector(self, view: Audience, query: SearchQuery) -> tuple[IndexHit, ...]: ...
    async def lexical(self, view: Audience, query: SearchQuery) -> tuple[IndexHit, ...]: ...


@runtime_checkable
class _RetrievalSnapshots(Protocol):
    def retrieval_snapshot(
        self, ctx: RequestContext
    ) -> AbstractAsyncContextManager[SecurityUnit]: ...


class _SnapshotView:
    """Lend the unit's ports while reserving transaction finalization for its owner."""

    def __init__(self, unit: SecurityUnit) -> None:
        self._unit = unit
        self.repository = unit.repository
        self.outbox = unit.outbox
        self.audit = unit.audit
        self.idempotency = unit.idempotency
        self.leases = unit.leases
        self.security = unit.security
        self.savepoint = unit.savepoint

    async def index_data(self) -> IndexData:
        return await index_data(self._unit)

    async def source_data(self) -> SourceData:
        return await source_data(self._unit)

    async def catalogue_data(self) -> CatalogueData:
        return await catalogue_data(self._unit)

    async def commit(self) -> None:
        raise StorageError("The retrieval snapshot context owns its transaction.")

    async def rollback(self) -> None:
        raise StorageError("The retrieval snapshot context owns its transaction.")


@asynccontextmanager
async def managed_snapshot(unit: SecurityUnit) -> AsyncIterator[SecurityUnit]:
    """Give a retrieval caller access to reads and roll back the owned unit on every exit."""
    try:
        yield _SnapshotView(unit)
    finally:
        await unit.rollback()


@asynccontextmanager
async def retrieval_snapshot(
    store: SecurityStore, ctx: RequestContext
) -> AsyncIterator[SecurityUnit]:
    """Read a consistent ranking view. Its context owns rollback and release.

    Explicit commit and rollback raise StorageError at the call. Reads can continue
    until the context exits. Native stores can open the view without a writer lock.
    """
    manager = (
        store.retrieval_snapshot(ctx)
        if isinstance(store, _RetrievalSnapshots)
        else managed_snapshot(await store.begin(ctx, write=False))
    )
    async with manager as unit:
        yield unit


@runtime_checkable
class _IndexUnit(Protocol):
    async def index_data(self) -> IndexData: ...


async def index_data(unit: UnitOfWork) -> IndexData:
    """Return an index bound to this transaction or refuse an unsupported store."""
    if not isinstance(unit, _IndexUnit):
        raise ConfigurationError("The store has no transactional search projection.")
    return await unit.index_data()
