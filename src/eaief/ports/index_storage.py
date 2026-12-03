"""Transaction-local projection used by the governed Index port."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError
from eaief.kernel.refs import Ref
from eaief.model import IndexEntry, IndexHit, SearchQuery
from eaief.model.object_access import Audience

from .storage import UnitOfWork


@dataclass(frozen=True)
class IndexState:
    """A snapshot of the published generation and its write version."""

    generation: str = "initial"
    version: int = 0


class IndexData(Protocol):
    """Access the current tenant's segments inside one transaction."""

    async def state(self) -> IndexState: ...
    async def publish(self, prior: IndexState, generation: str) -> None: ...
    async def put(self, generation: str, entry: IndexEntry) -> bool: ...
    async def remove(self, generation: str, ref: Ref) -> bool: ...
    async def discard(self, generation: str) -> None: ...
    async def lexical(self, view: Audience, query: SearchQuery) -> tuple[IndexHit, ...]: ...


@runtime_checkable
class _IndexUnit(Protocol):
    async def index_data(self) -> IndexData: ...


async def index_data(unit: UnitOfWork) -> IndexData:
    """Return an index bound to this transaction or refuse an unsupported store."""
    if not isinstance(unit, _IndexUnit):
        raise ConfigurationError("The store has no transactional search projection.")
    return await unit.index_data()
