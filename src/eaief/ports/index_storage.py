"""Transaction-local projection used by the governed Index port."""

from collections.abc import Iterator
from contextlib import AbstractAsyncContextManager, AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import IndexEntry, IndexHit, SearchQuery
from eaief.model.information import LifecycleStatus
from eaief.model.object_access import Audience

from .storage import SecurityStore, SecurityUnit, UnitOfWork, transaction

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


def retrieval_snapshot(
    store: SecurityStore, ctx: RequestContext
) -> AbstractAsyncContextManager[SecurityUnit]:
    """Read one consistent ranking view without reserving a native writer."""
    if isinstance(store, _RetrievalSnapshots):
        return store.retrieval_snapshot(ctx)
    return transaction(store, ctx, write=False)


@runtime_checkable
class _IndexUnit(Protocol):
    async def index_data(self) -> IndexData: ...


async def index_data(unit: UnitOfWork) -> IndexData:
    """Return an index bound to this transaction or refuse an unsupported store."""
    if not isinstance(unit, _IndexUnit):
        raise ConfigurationError("The store has no transactional search projection.")
    return await unit.index_data()
