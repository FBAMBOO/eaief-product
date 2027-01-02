"""The writer for task edges, operation revisions, run cursors and timer generations."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TypeVar

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import IllegalTransition, InvalidValue, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    MACHINES,
    Event,
    ModeDecision,
    Operation,
    PolicyDecision,
    Revision,
    StateChange,
    Task,
    TaskState,
    WorkflowRun,
    WorkflowTimer,
    transition,
)
from eaief.ports.storage import SecurityUnit
from eaief.ports.workflow import Access, Advance, Barrier
from eaief.ports.workflow_storage import DispatchStatus, workflow_data

R = TypeVar("R", bound=Revision)
CLOSED = {"failed", "cancelled", "completed"}


def ref(row: Revision) -> Ref:
    kind = {"tsk": "task", "opr": "operation", "evt": "event"}.get(row.prefix, "other_registered")
    return Ref(kind, row.id, row.revision, row.tenant)


def anchor(row: WorkflowRun) -> Ref:
    return Ref("other_registered", row.id, 1, row.tenant)


@dataclass(frozen=True)
class Position:
    run: WorkflowRun
    task: Task
    operation: Operation


async def read(unit: SecurityUnit, run: Ref) -> Position:
    head = await (await workflow_data(unit)).head(run)
    current = await (await unit.repository(WorkflowRun)).get(head)
    task = await (await unit.repository(Task)).get(current.task)
    op = await (await unit.repository(Operation)).get(current.operation)
    if op.run != run or op.task != current.task or task.run not in (None, run):
        raise StorageConflict("Inconsistent workflow position.")
    return Position(current, task, op)


@dataclass
class Changes:
    """Collect exactly the references published by a single authorised transaction."""

    access: Access
    unit: SecurityUnit
    context: RequestContext
    decision: PolicyDecision
    barrier: Barrier
    records: list[Ref] = field(default_factory=list)
    events: list[Ref] = field(default_factory=list)
    proof: tuple[tuple[Ref, str], ...] = ()

    def author(self, model: type[Revision]) -> str:
        if model is WorkflowTimer:
            return next(
                c.principal for c in self.access.coordinators if c.tenant == self.context.tenant
            )
        return self.context.principal

    def metadata(self, model: type[Revision]) -> dict[str, Any]:
        return dict(
            id=self.access.ids.new(model.prefix),
            tenant=self.context.tenant,
            revision=1,
            created_at=self.access.clock.now(),
            created_by=self.author(model),
        )

    async def save(self, row: R) -> R:
        await (await self.unit.repository(type(row))).append(row, row.revision - 1)
        self.records.append(ref(row))
        return row

    async def revise(self, row: R, **changes: object) -> R:
        values = {name: getattr(row, name) for name in type(row).model_fields if name != "digest"}
        values.update(
            revision=row.revision + 1,
            created_at=self.access.clock.now(),
            created_by=self.author(type(row)),
            **changes,
        )
        return await self.save(type(row)(**values))

    async def audit(self) -> None:
        await self.access.record(
            self.unit, self.context, self.decision, tuple(self.records + self.events), self.proof
        )

    async def move(
        self,
        task: Task,
        run: Ref,
        target: TaskState,
        reason: str | None = None,
        outcome: str | None = None,
        *,
        delivery: Ref | None = None,
        review: Ref | None = None,
        specification: Ref | None = None,
        mode: ModeDecision | None = None,
    ) -> Task:
        if (task.state, target) == ("blocked", "partial"):
            raise IllegalTransition("A blocked run must first be resumed.")
        transition("task", task.state, target)
        if mode is not None:
            if (
                mode.previous != task.mode_decision
                or mode.task.id != task.id
                or mode.tenant != task.tenant
                or mode.created_by != self.context.principal
                or (mode.effective != task.effective_mode and target != TaskState.BLOCKED)
            ):
                raise StorageConflict("The control-mode comparison does not match this task.")
            await self.save(mode)
        changed = await self.revise(
            task,
            mode_decision=ref(mode) if mode else task.mode_decision,
            state=target,
            run=run,
            transition_reason=reason,
            outcome=outcome,
            delivery=delivery,
            review=review,
            specification=specification or task.specification,
        )
        event = Event(
            **self.metadata(Event),
            source="urn:eaief:workflow",
            subject=task.id,
            time=changed.created_at,
            type=f"eaief.task.{task.state}_to_{target}.v1",
            data=StateChange(
                kind="transition", previous=task.state, current=target, reason=reason or "stage"
            ),
        )
        await (await self.unit.outbox()).append(event)
        self.events.append(ref(event))
        return changed

    async def reverse_mismatch(
        self, task: Task, run: Ref, result: Advance, status: DispatchStatus | None
    ) -> Task:
        """Only a declared settlement stage may take the two successful edges in this fenced transaction."""
        if task.state != TaskState.RECONCILING:
            raise InvalidValue("A replan requires a configured earlier stage.")
        if (
            status is None
            or status.original.state != "compensated"
            or status.settled is None
            or status.settled[0].kind != "execution"
            or status.settled[0].id != status.original.id
            or result.outputs != (status.settled,)
        ):
            raise StorageConflict("The compensation does not match the dispatch.")
        self.records.append(status.settled[0])
        intermediate = await self.move(task, run, TaskState.VALIDATING)
        self.barrier("intermediate", ref(intermediate))
        return await self.move(intermediate, run, TaskState.ENRICHING)

    async def stop(self, task: Task, run: Ref, reason: str) -> Task:
        target = TaskState.CANCELLED if reason == "cancellation" else TaskState.FAILED
        if task.state in ("executing", "cancel_requested"):
            raise StorageConflict("Reconcile outstanding execution before ending a task.")
        if target not in MACHINES["task"].edges[task.state]:
            via = TaskState.ENRICHING if task.state == "retry_wait" else TaskState.BLOCKED
            task = await self.move(task, run, via, reason)
            self.barrier("intermediate", ref(task))
        return await self.move(task, run, target, reason)

    async def timer(self, run: WorkflowRun, state: str) -> WorkflowTimer | None:
        if run.timer is not None:
            timer = await (await self.unit.repository(WorkflowTimer)).get(run.timer)
            if timer.run != anchor(run) or timer.target != run.waiting or timer.state != "pending":
                raise StorageConflict("Stale wake-up.")
            return await self.revise(timer, state=state)
        return None

    async def publish(
        self,
        pos: Position,
        task: Task,
        due: datetime | None,
        *,
        problem: str | None = None,
        **cursor: object,
    ) -> Operation:
        status = {
            "completed": "completed",
            "partial": "completed",
            "failed": "failed",
            "cancelled": "cancelled",
        }.get(task.state, "running")
        op = await self.revise(
            pos.operation,
            task=ref(task),
            status=status,
            result=ref(task) if status == "completed" else None,
            problem_code=problem,
        )
        run = await self.revise(pos.run, task=ref(task), operation=ref(op), **cursor)
        await (await workflow_data(self.unit)).track(run, None if status in CLOSED else due)
        await self.audit()
        return op
