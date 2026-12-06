"""Append and address immutable context revisions in a tenant transaction."""

from typing import Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError
from eaief.kernel.refs import Ref
from eaief.model import ContextPackage

from .storage import UnitOfWork


class ContextData(Protocol):
    """Store no secondary source-text copy. Reads verify both content and envelope."""

    async def head(self, lineage: str) -> Ref | None: ...
    async def find(self, lineage: str, content: str) -> Ref | None: ...
    async def get(self, ref: Ref) -> ContextPackage: ...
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
