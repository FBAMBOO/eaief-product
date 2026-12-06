"""Append and address immutable context revisions in a tenant transaction."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError
from eaief.kernel.refs import Ref
from eaief.model import ContextItem, ContextPackage, JsonObject

from .storage import UnitOfWork


@dataclass(frozen=True)
class StoredSegment:
    evidence: Ref
    object_ref: Ref
    locator: str
    text_digest: str
    item: ContextItem | None
    compression: tuple[str, ...]
    pinned: bool


@dataclass(frozen=True)
class StoredContext:
    """Verified metadata and surviving bytes. Only explicit erasure yields a missing item."""

    reference: Ref
    task: Ref
    header: JsonObject
    segments: tuple[StoredSegment, ...]
    complete: ContextPackage | None


class ContextData(Protocol):
    """Store no secondary source-text copy. Reads verify both content and envelope."""

    async def head(self, lineage: str) -> Ref | None: ...
    async def find(self, lineage: str, content: str) -> Ref | None: ...
    async def get(self, ref: Ref) -> ContextPackage: ...
    async def snapshot(self, ref: Ref) -> StoredContext: ...
    async def versions(self, task: Ref) -> tuple[Ref, ...]: ...
    async def dependents(self, cause: Ref) -> tuple[Ref, ...]: ...
    async def erase(self, source_object: Ref) -> None: ...
    async def inputs(self, package: Ref) -> tuple[tuple[Ref, Ref], ...]: ...
    async def erased(self, ref: Ref) -> bool: ...
    async def task(self, ref: Ref) -> Ref: ...
    async def append(self, package: ContextPackage) -> None: ...


@runtime_checkable
class _ContextUnit(Protocol):
    async def context_data(self) -> ContextData: ...


async def context_data(unit: UnitOfWork) -> ContextData:
    if not isinstance(unit, _ContextUnit):
        raise ConfigurationError("Context storage is unavailable.")
    return await unit.context_data()
