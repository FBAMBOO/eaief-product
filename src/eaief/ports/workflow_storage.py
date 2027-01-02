"""Scheduling and checkpoint projections inside the same tenant transaction as the run."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError, MissingRecord, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import Execution, Lease, Receipt, RequestExecution, StageCheckpoint, WorkflowRun

from .action_storage import action_data
from .storage import UnitOfWork

# Projection timestamp in UTC microseconds and the run identifier, in store order.
DueKey = tuple[int, str]


@dataclass(frozen=True)
class DuePage:
    """A nonempty page with the inclusive limit fixed at the first read."""

    upper: DueKey
    entries: tuple[tuple[DueKey, Ref], ...]


class WorkflowData(Protocol):
    """Expose the run head, bounded due work and immutable step positions."""

    async def current_task(self, task: Ref) -> bool: ...
    async def head(self, run: Ref) -> Ref: ...
    async def track(self, run: WorkflowRun, due: datetime | None) -> None: ...
    async def leased_until(self, run: Ref, expiry: datetime) -> None: ...
    async def due(self, now: datetime, limit: int) -> tuple[Ref, ...]: ...
    async def due_page(
        self, now: datetime, limit: int, *, after: DueKey | None, upper: DueKey | None
    ) -> DuePage | None:
        """Read due anchors in (due, run) order in (after, upper], fixing a missing upper."""
        ...

    async def checkpoint(self, step: StageCheckpoint) -> None: ...
    async def steps(self, run: Ref, stage: str) -> tuple[Ref, ...]: ...
    async def withdraw(self, run: Ref) -> None: ...
    async def renew(self, lease: Lease, seconds: int) -> Lease: ...


@runtime_checkable
class WorkflowStore(Protocol):
    """Declare transaction-local renewal and work indexing at construction.

    Implement supports_due_pages() to confirm each unit provides WorkflowData.due_page().
    """

    def supports_workflow(self) -> bool: ...
    def supports_due_pages(self) -> bool: ...


@runtime_checkable
class _WorkflowUnit(Protocol):
    async def workflow_data(self) -> WorkflowData: ...


async def workflow_data(unit: UnitOfWork) -> WorkflowData:
    """Require the workflow-specific capabilities of the active transaction."""
    if not isinstance(unit, _WorkflowUnit):
        raise ConfigurationError("Workflow scheduling requires indexed work and lease renewal.")
    return await unit.workflow_data()


@dataclass(frozen=True)
class DispatchStatus:
    """The dispatched execution and the evidence that currently holds or settles it."""

    original: Execution
    pending: Ref | None
    settled: tuple[Ref, str] | None


async def proposed_action(
    unit: UnitOfWork, proposal: StageCheckpoint, task: Ref
) -> RequestExecution:
    """Resolve the independent proposal evidence before interpreting a dispatch."""
    if len(proposal.outputs) < 4:
        raise StorageConflict("Inconsistent proposal checkpoint.")
    address, expected = proposal.outputs[-1]
    try:
        request = await (await unit.repository(RequestExecution)).get(address)
    except MissingRecord as exc:
        raise StorageConflict("Missing proposed action.") from exc
    if request.digest != expected or request.intent.task != task:
        raise StorageConflict("The proposed action changed.")
    return request


async def dispatch_status(
    unit: UnitOfWork, step: StageCheckpoint, dispatch_stage: str, request: RequestExecution
) -> DispatchStatus | None:
    """Read the dispatch and any reversal in the caller's snapshot. Never drive the broker."""
    if step.stage != dispatch_stage or len(step.outputs) != 2:
        raise StorageConflict("Inconsistent dispatch checkpoint.")
    address, expected = step.outputs[1]
    try:
        if address.kind != "execution":
            command = await (await unit.repository(RequestExecution)).get(address)
            if command.digest != expected or command.intent.task.id != step.outputs[0][0].id:
                raise StorageConflict("Inconsistent refused request.")
            if command != request:
                raise StorageConflict("Dispatch does not match the proposed action.")
            return None

        data = await action_data(unit)
        repo = await unit.repository(Execution)

        async def latest(target: Ref) -> tuple[Ref, Execution]:
            pointer = await data.latest("execution-journal", target.id)
            if pointer is None or pointer.target.id != target.id:
                raise StorageConflict("Missing execution journal.")
            return pointer.target, await repo.get(pointer.target)

        saved = await repo.get(address)
        if saved.digest != expected or saved.compensates is not None:
            raise StorageConflict("Inconsistent execution evidence.")
        intent = request.intent
        if (
            saved.intent != Ref("other_registered", intent.id, intent.revision, intent.tenant)
            or saved.plan != intent.plan
            or saved.idempotency_key != request.idempotency_key
        ):
            raise StorageConflict("Dispatch does not match the proposed action.")
        parent, original = await latest(address)
        link = await data.latest("execution-compensation", parent.id)
        if link is None:
            if original.state in (
                "verified",
                "failed_pre_submit",
                "cancelled_before_submit",
            ) and not (await data.get("compensation-manual", parent.id, 1)):
                return DispatchStatus(original, None, (parent, original.digest))
            return DispatchStatus(original, parent, None)

        target, child = await latest(link.target)
        if child.compensates is None or child.compensates.id != parent.id:
            raise StorageConflict("Unrelated compensating execution.")
        if child.state != "verified":
            return DispatchStatus(original, target, None)
        proof = await data.latest("execution-receipt", child.id)
        if proof is None:
            raise StorageConflict("Missing compensation receipt.")
        receipt = await (await unit.repository(Receipt)).get(proof.target)
        if receipt.execution.id != target.id or receipt.comparison != "match":
            raise StorageConflict("Inconsistent compensation receipt.")
        if original.state == "verified":
            return DispatchStatus(original, None, (target, child.digest))
        if original.state == "compensated":
            return DispatchStatus(original, None, (parent, original.digest))
        return DispatchStatus(original, parent, None)
    except MissingRecord as exc:
        raise StorageConflict("Missing dispatch evidence.") from exc
