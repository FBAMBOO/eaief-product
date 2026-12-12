"""Scheduling and checkpoint projections inside the same tenant transaction as the run."""

from datetime import datetime
from typing import Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError
from eaief.kernel.refs import Ref
from eaief.model import Lease, StageCheckpoint, WorkflowRun

from .storage import UnitOfWork


class WorkflowData(Protocol):
    """Expose the run head, bounded due work and immutable step positions."""

    async def current_task(self, task: Ref) -> bool: ...
    async def head(self, run: Ref) -> Ref: ...
    async def track(self, run: WorkflowRun, due: datetime | None) -> None: ...
    async def leased_until(self, run: Ref, expiry: datetime) -> None: ...
    async def due(self, now: datetime, limit: int) -> tuple[Ref, ...]: ...
    async def checkpoint(self, step: StageCheckpoint) -> None: ...
    async def withdraw(self, run: Ref) -> None: ...
    async def renew(self, lease: Lease, seconds: int) -> Lease: ...


@runtime_checkable
class WorkflowStore(Protocol):
    """Declare transaction-local renewal and work indexing at construction."""

    def supports_workflow(self) -> bool: ...


@runtime_checkable
class _WorkflowUnit(Protocol):
    async def workflow_data(self) -> WorkflowData: ...


async def workflow_data(unit: UnitOfWork) -> WorkflowData:
    """Require the workflow-specific capabilities of the active transaction."""
    if not isinstance(unit, _WorkflowUnit):
        raise ConfigurationError("Workflow scheduling requires indexed work and lease renewal.")
    return await unit.workflow_data()
