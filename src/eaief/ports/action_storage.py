"""Transaction-local immutable addresses for governed actions."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError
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


@runtime_checkable
class _ActionUnit(Protocol):
    async def action_data(self) -> ActionData: ...


async def action_data(unit: UnitOfWork) -> ActionData:
    """Open governed action storage or raise ConfigurationError on an incompatible store."""
    if not isinstance(unit, _ActionUnit):
        raise ConfigurationError("Governed action storage is unavailable.")
    return await unit.action_data()
