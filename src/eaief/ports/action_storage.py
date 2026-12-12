"""Transaction-local immutable addresses for governed actions."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import JsonObject

from .storage import UnitOfWork


@dataclass(frozen=True)
class ActionLink:
    """One immutable indexed reference and its canonical supporting document."""

    sequence: int
    target: Ref
    document: JsonObject


class ActionData(Protocol):
    """Read tenant-local relation slots and append one unique record per slot."""

    async def get(self, relation: str, owner: str, sequence: int) -> ActionLink | None: ...
    async def latest(self, relation: str, owner: str) -> ActionLink | None: ...
    async def append(self, relation: str, owner: str, link: ActionLink) -> None: ...
    async def track(
        self, execution: str, state: str, expires: datetime, compensation_claim: str | None
    ) -> None: ...
    async def due(self, state: str, now: datetime, limit: int) -> tuple[str, ...]: ...
    async def compensation(self, original: str) -> str | None: ...


@runtime_checkable
class _ActionUnit(Protocol):
    async def action_data(self) -> ActionData: ...


async def action_data(unit: UnitOfWork) -> ActionData:
    """Open governed action storage or raise ConfigurationError on an incompatible store."""
    if not isinstance(unit, _ActionUnit):
        raise ConfigurationError("Governed action storage is unavailable.")
    return await unit.action_data()


@runtime_checkable
class ActionClaims(Protocol):
    """Cross-process target exclusion independent of the store's transaction writer."""

    def target_claim(self, key: str) -> AbstractAsyncContextManager[None]: ...


class TargetClaimBusy(StorageConflict):
    """Another owner holds the interlock through a transport exchange."""
