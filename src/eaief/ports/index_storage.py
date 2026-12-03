"""Transaction-local projection used by the governed Index port."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import IndexEntry, IndexHit, SearchQuery
from eaief.model.information import LifecycleStatus
from eaief.model.object_access import Audience

from .storage import UnitOfWork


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


class IndexData(Protocol):
    """Access the current tenant's segments inside one transaction."""

    async def state(self) -> IndexState: ...
    async def publish(self, prior: IndexState, generation: str, consumed: int = 0) -> None: ...
    async def put(self, generation: str, entry: IndexEntry) -> bool: ...
    async def remove_object(self, generation: str, identifier: str) -> None: ...
    async def remove(self, generation: str, ref: Ref) -> bool: ...
    async def discard(self, generation: str) -> None: ...
    async def vector_available(self) -> bool: ...
    async def vector(self, view: Audience, query: SearchQuery) -> tuple[IndexHit, ...]: ...
    async def lexical(self, view: Audience, query: SearchQuery) -> tuple[IndexHit, ...]: ...


@runtime_checkable
class _IndexUnit(Protocol):
    async def index_data(self) -> IndexData: ...


async def index_data(unit: UnitOfWork) -> IndexData:
    """Return an index bound to this transaction or refuse an unsupported store."""
    if not isinstance(unit, _IndexUnit):
        raise ConfigurationError("The store has no transactional search projection.")
    return await unit.index_data()
