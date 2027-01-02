"""Local, store-backed workflow engine. One fenced transaction closes one stage."""

import builtins
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Literal, Self

import anyio
from pydantic import BaseModel, ConfigDict, Field, model_validator

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    EAIEFError,
    InvalidValue,
    MissingRecord,
    OperationTimeout,
    PolicyDenied,
    StorageConflict,
    StorageError,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    HumanStep,
    IdempotencyEntry,
    JsonObject,
    Lease,
    Operation,
    RequestEnvelope,
    ResumeTask,
    RunTask,
    SignalReceipt,
    StageCheckpoint,
    Task,
    TaskState,
    WorkflowRun,
    WorkflowSignal,
    WorkflowTimer,
    transition,
)
from eaief.ports.storage import Idempotency, SecurityUnit, require_lease
from eaief.ports.workflow import Access, Advance, Barrier, Invocation, Stage, Step
from eaief.ports.workflow_storage import (
    DispatchStatus,
    DueKey,
    DuePage,
    WorkflowStore,
    dispatch_status,
    proposed_action,
    workflow_data,
)

from .records import CLOSED, Changes, Position, anchor, read, ref

# A child inherits the markers of the sweeps that started it, even across engines.
_sweeps: ContextVar[tuple[object, ...]] = ContextVar("workflow_sweeps", default=())


async def _suspended(unit: SecurityUnit, timer: WorkflowTimer) -> bool:
    if timer.kind != "human":
        return True
    step = await (await unit.repository(HumanStep)).get(timer.target)
    answers = await unit.idempotency("workflow." + step.kind)
    return await answers.lookup(step.id) is None


async def _epoch(unit: SecurityUnit, run_id: str) -> int:
    reopened = await (await unit.security()).get("workflow-reopened", run_id)
    return int(str(reopened.unpack()["revision"])) if reopened else 0


async def _reopened(unit: SecurityUnit, run_id: str, revision: int) -> None:
    """Advance the iteration epoch. A new iteration without a task move (an enriching task
    re-evaluated, 229.31) still moves past every earlier epoch."""
    epoch = max(revision, await _epoch(unit, run_id) + 1)
    await (await unit.security()).put("workflow-reopened", run_id, JsonObject({"revision": epoch}))


def _noop(point: str, record: Ref) -> None:
    pass


class Options(BaseModel):
    """No dynamic stage, hook, credential or store location is taken from a signal."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    lease_seconds: int = Field(gt=0)
    renew_seconds: int = Field(gt=0)
    stage_seconds: int = Field(gt=0)
    task_seconds: int = Field(gt=0)
    retry_seconds: int = Field(gt=0)
    retries: int = Field(ge=0)
    tick_seconds: int = Field(gt=0)
    tenant_limit: int = Field(gt=0)
    tick_limit: int = Field(gt=0)

    @model_validator(mode="after")
    def _bounds(self) -> Self:
        if self.renew_seconds + self.stage_seconds >= self.lease_seconds:
            raise ValueError("Renewal and store-only stage bounds must fit inside a lease.")
        return self

    def bind(
        self, access: Access, stages: tuple[Stage, ...], *, barrier: Barrier = _noop
    ) -> "Local":
        """Bind trusted host capabilities after validating the installation."""
        return Local(self, access, stages, barrier)


# Keep the public problem type and code. Only the checked digest branch sets this marker.
_PIPELINE_MISMATCH = "_workflow_pipeline_mismatch"


@dataclass(frozen=True)
class Tick:
    """A bounded scan reports each failure without exposing stage content."""

    processed: tuple[Ref, ...]
    failed: tuple[tuple[Ref, str], ...]
    # Optional diagnostic data belongs to this result, never to the next caller of tick.
    # Each tuple is (tenant, run ID, reason). Discovery has no run.
    acquisition_refusals: tuple[tuple[str, str | None, str], ...] = field(
        default=(), compare=False, repr=False
    )


async def _replay(bindings: Idempotency, key: str, fingerprint: str) -> Ref | None:
    entry = await bindings.lookup(key)
    if entry is None:
        return None
    if entry.fingerprint != fingerprint:
        raise StorageConflict("The request key has different arguments.")
    return entry.result


class Local:
    """Coordinate short store-only stages through the configured service for each tenant."""

    def __init__(
        self, options: Options, access: Access, stages: tuple[Stage, ...], barrier: Barrier
    ) -> None:
        # The legacy declaration can be present without the ordered page capability.
        workflow = getattr(access.store, "supports_workflow", None)
        if not callable(workflow) or not workflow():
            raise ConfigurationError("Workflow scheduling requires indexed work and lease renewal.")
        pages = getattr(access.store, "supports_due_pages", None)
        if not isinstance(access.store, WorkflowStore) or not callable(pages) or not pages():
            raise ConfigurationError("Workflow scheduling requires ordered due pages.")
        if (
            not stages
            or any(
                s.after_answer is not None and not 0 <= s.after_answer < index
                for index, s in enumerate(stages)
            )
            or any(
                (s.settles is None) != (s.proposal is None)
                or (
                    s.settles is not None
                    and (
                        index == 0
                        or stages[index - 1].name != s.settles
                        or stages[index - 1].prepare is None
                        or sum(
                            prior.name == s.proposal and prior.prepare is not None
                            for prior in stages[: index - 1]
                        )
                        != 1
                    )
                )
                for index, s in enumerate(stages)
            )
            or len({(s.name, s.iteration) for s in stages}) != len(stages)
            or any(not s.name.strip() or not s.version.strip() or s.iteration < 0 for s in stages)
        ):
            raise ConfigurationError("Configure unique, versioned workflow stages.")
        self.options = options
        self.access = access
        self.stages = stages
        self._has_settlement = any(s.settles is not None for s in stages)
        self.barrier = barrier
        self.pipeline = digest(
            [
                options.model_dump(mode="json"),
                [
                    [
                        s.name,
                        s.version,
                        s.iteration,
                        s.signal,
                        *(["resume-question"] if s.resume_question else []),
                        *([s.after_answer] if s.after_answer is not None else []),
                        *([f"settles:{s.settles}"] if s.settles is not None else []),
                        *([f"proposal:{s.proposal}"] if s.proposal is not None else []),
                    ]
                    for s in stages
                ],
            ]
        )
        self._services = {c.tenant: c for c in access.coordinators}
        self._rotation = 0
        self._tick_lock = anyio.Lock()
        self._active_sweep: object | None = None
        self._positions: dict[str, tuple[DueKey, DueKey]] = {}

    def _service(self, run: Ref) -> RequestContext:
        if run.tenant not in self._services:
            raise MissingRecord("No coordinator for this tenant.")
        return self._services[run.tenant]

    @asynccontextmanager
    async def _write(self, ctx: RequestContext, action: str, target: Ref) -> AsyncIterator[Changes]:
        async with self.access.open(ctx, action, target, write=True) as (unit, decision):
            yield Changes(self.access, unit, ctx, decision, self.barrier)

    async def start(self, context: RequestContext, task: Task, idempotency_key: str) -> Operation:
        target = ref(task)
        if self._service(target).principal == context.principal:
            raise InvalidValue("The coordinator cannot request a task.")
        key = digest([context.principal, idempotency_key])
        fingerprint = digest([task.model_dump(mode="json"), self.pipeline])
        async with self._write(context, "start", target) as change:
            unit = change.unit
            bindings = await unit.idempotency("workflow.start")
            prior = await _replay(bindings, key, fingerprint)
            if prior:
                return await (await unit.repository(Operation)).get(prior)
            stored = await (await unit.repository(Task)).get(target)
            request = await (await unit.repository(RequestEnvelope)).get(stored.request)
            if (
                stored != task
                or task.state != TaskState.RECEIVED
                or task.run is not None
                or task.revision != 1
                or not await (await workflow_data(unit)).current_task(target)
                or request.principal != context.principal
            ):
                raise StorageConflict("A workflow requires its requester's initial task.")
            if await (await unit.idempotency("workflow.task")).lookup(task.id):
                raise StorageConflict("The task already has a run.")
            command = await change.save(
                RunTask(**change.metadata(RunTask), idempotency_key=idempotency_key, task=target)
            )
            meta = change.metadata(WorkflowRun)
            run = Ref("other_registered", meta["id"], 1, context.tenant)
            op = await change.save(
                Operation(
                    **change.metadata(Operation),
                    command=ref(command),
                    status="pending",
                    task=target,
                    run=run,
                )
            )
            now = self.access.clock.now()
            row = await change.save(
                WorkflowRun(
                    **meta,
                    task=target,
                    principal=request.principal,
                    trace_id=request.trace_id,
                    pipeline_digest=self.pipeline,
                    deadline=now + timedelta(seconds=self.options.task_seconds),
                    cursor=0,
                    operation=ref(op),
                )
            )
            await (await workflow_data(unit)).track(row, now)
            await bindings.bind(IdempotencyEntry(key=key, fingerprint=fingerprint, result=ref(op)))
            await (await unit.idempotency("workflow.task")).bind(
                IdempotencyEntry(key=task.id, fingerprint=fingerprint, result=run)
            )
            await change.audit()
            return op

    async def query(self, context: RequestContext, run: Ref) -> Operation:
        async with self.access.open(context, "query", run, write=False) as (unit, _):
            pos = await read(unit, run)
            if pos.run.principal != context.principal:
                raise PolicyDenied()
            return pos.operation

    async def _pending_disposition(
        self, unit: SecurityUnit, pos: Position
    ) -> DispatchStatus | None:
        """Read only the dispatch of this run and round, never an earlier execution."""
        if pos.task.state not in (TaskState.RECONCILING, TaskState.VALIDATING):
            return None
        # Only the opening pipeline can say that it has no settlement stage.
        if pos.run.pipeline_digest != self.pipeline:
            raise StorageConflict("Incompatible pipeline.")
        if not self._has_settlement:
            return None
        if not 0 < pos.run.cursor < len(self.stages):
            raise StorageConflict("Missing previous stage.")
        previous = self.stages[pos.run.cursor - 1]
        dispatch = self.stages[pos.run.cursor].settles
        if dispatch is None:
            if pos.task.state == TaskState.RECONCILING:
                raise StorageConflict("Missing dispatch.")
            return None
        if previous.name != dispatch or previous.prepare is None:
            raise StorageConflict("Missing dispatch.")
        offset = pos.task.specification.revision - 1 + await _epoch(unit, pos.run.id)
        index = await unit.idempotency("workflow.stage")

        async def checkpoint(stage: Stage) -> StageCheckpoint:
            iteration = stage.iteration + offset
            entry = await index.lookup(digest([pos.run.id, stage.name, iteration]))
            if entry is None:
                raise StorageConflict("Missing previous stage.")
            try:
                row = await (await unit.repository(StageCheckpoint)).get(entry.result)
            except MissingRecord as exc:
                raise StorageConflict("Missing previous stage.") from exc
            if (
                row.digest != entry.fingerprint
                or row.run != anchor(pos.run)
                or row.stage != stage.name
                or row.iteration != iteration
            ):
                raise StorageConflict("Inconsistent previous stage.")
            return row

        step = await checkpoint(previous)
        if len(step.outputs) != 2 or step.outputs[0] != (ref(pos.task), pos.task.digest):
            raise StorageConflict("Inconsistent previous stage.")
        name = self.stages[pos.run.cursor].proposal
        proposal = next(
            s for s in self.stages[: pos.run.cursor - 1] if s.name == name and s.prepare is not None
        )
        task = Ref("task", pos.task.id, 1, pos.task.tenant)
        request = await proposed_action(unit, await checkpoint(proposal), task)
        status = await dispatch_status(unit, step, dispatch, request)
        if status is None and pos.task.state == TaskState.RECONCILING:
            raise StorageConflict("Missing execution record.")
        return status

    async def _ending(self, change: Changes, pos: Position) -> Advance:
        status = await self._pending_disposition(change.unit, pos)
        if status is None:
            return Advance()
        if status.settled is None:
            raise StorageConflict("Reconcile outstanding execution before ending a task.")
        change.records.append(status.settled[0])
        return Advance(outputs=(status.settled,))

    async def cancel(self, context: RequestContext, run: Ref, reason: str) -> Operation:
        if not reason.strip():
            raise InvalidValue("Cancellation requires a reason.")
        async with self._write(context, "cancel", run) as change:
            pos = await read(change.unit, run)
            if pos.run.principal != context.principal:
                raise PolicyDenied()
            key = digest([context.principal, context.request_id])
            fingerprint = digest([run.id, reason])
            bindings = await change.unit.idempotency("workflow.cancel")
            prior = await _replay(bindings, key, fingerprint)
            if prior:
                return await (await change.unit.repository(Operation)).get(prior)
            if pos.operation.status in CLOSED:
                raise StorageConflict("The run has ended.")
            if pos.run.pipeline_digest != self.pipeline and pos.task.state in (
                TaskState.EXECUTING,
                TaskState.CANCEL_REQUESTED,
                TaskState.RECONCILING,
                TaskState.VALIDATING,
            ):
                status = await self.access.foreign(change.unit, pos.run, pos.task)
                if not status.proof or status.pending is not None:
                    raise StorageConflict("Reconcile outstanding execution before ending a task.")
                change.proof = status.proof
                change.records.extend(ref for ref, _ in status.proof)
            else:
                await self._ending(change, pos)
            await (await workflow_data(change.unit)).withdraw(run)
            closed_timer = await change.timer(pos.run, "cancelled")
            if closed_timer and closed_timer.kind == "human":
                question = await (await change.unit.repository(HumanStep)).get(closed_timer.target)
                await change.revise(question, state="cancelled")
            if change.proof and pos.task.state in (TaskState.EXECUTING, TaskState.CANCEL_REQUESTED):
                task = pos.task
                if task.state == TaskState.EXECUTING:
                    task = await change.move(task, run, TaskState.CANCEL_REQUESTED, "cancellation")
                    self.barrier("intermediate", ref(task))
                task = await change.move(task, run, TaskState.CANCELLED, "cancellation")
            elif pos.task.state == TaskState.EXECUTING:
                task = await change.move(pos.task, run, TaskState.CANCEL_REQUESTED, "cancellation")
            else:
                task = await change.stop(pos.task, run, "cancellation")
            op = await change.publish(
                pos, task, self.access.clock.now(), waiting=None, timer=None, problem="cancelled"
            )
            await bindings.bind(IdempotencyEntry(key=key, fingerprint=fingerprint, result=ref(op)))
            return op

    async def signal(self, context: RequestContext, run: Ref, signal: WorkflowSignal) -> None:
        key = digest([context.principal, signal.idempotency_key])
        fingerprint = digest([run.id, signal.model_dump(mode="json")])
        async with self._write(context, "signal", run) as change:
            pos = await read(change.unit, run)
            if pos.run.principal != context.principal:
                raise PolicyDenied()
            bindings = await change.unit.idempotency("workflow.signal")
            if await _replay(bindings, key, fingerprint):
                return
            row = pos.run
            if (
                pos.operation.status in CLOSED
                or row.pipeline_digest != self.pipeline
                or row.timer is None
                or row.waiting is None
                or row.cursor == 0
                or self.stages[row.cursor - 1].signal != signal.name
                or signal.arguments.unpack() != {"step": row.waiting.id}
            ):
                raise InvalidValue("The signal does not address an open step.")
            timer = await (await change.unit.repository(WorkflowTimer)).get(row.timer)
            now = self.access.clock.now()
            if timer.kind != "wake" or now >= min(timer.due, row.deadline):
                raise StorageConflict("The waiting step has expired.")
            closed = await change.timer(row, "cancelled")
            if closed is None:
                raise StorageConflict("Missing timer.")
            receipt = await change.save(
                SignalReceipt(
                    **change.metadata(SignalReceipt),
                    run=run,
                    step=row.waiting,
                    name=signal.name,
                    key=key,
                    fingerprint=fingerprint,
                    result=ref(closed),
                )
            )
            await bindings.bind(
                IdempotencyEntry(key=key, fingerprint=fingerprint, result=ref(receipt))
            )
            await change.publish(pos, pos.task, now, waiting=None, timer=None)

    async def reopen(self, context: RequestContext, run: Ref, command: ResumeTask) -> bool:
        """Return to assessment once per explicit, current blocked-task request."""
        restart = {s.after_answer for s in self.stages if s.after_answer is not None}
        if len(restart) != 1:
            raise ConfigurationError("The pipeline has no unique reassessment stage.")
        fingerprint = digest(command.model_dump(mode="json"))
        key = digest([context.principal, run.id, command.idempotency_key])
        async with self._write(context, "resume", run) as change:
            unit = change.unit
            pos = await read(unit, run)
            if (
                pos.run.principal != context.principal
                or command.task.id != pos.task.id
                or command.tenant != run.tenant
                or command.created_by != context.principal
                or pos.run.pipeline_digest != self.pipeline
            ):
                raise PolicyDenied()
            bindings = await unit.idempotency("workflow.reopen")
            if await _replay(bindings, key, fingerprint):
                return False
            now = self.access.clock.now()
            if pos.task.state != TaskState.BLOCKED or now >= pos.run.deadline:
                raise StorageConflict("A live blocked task is required.")
            timer = await change.timer(pos.run, "cancelled")
            if timer is None or timer.kind != "deadline":
                raise StorageConflict("The suspension has changed.")
            task = await change.move(pos.task, run, TaskState.ENRICHING)
            # A new assessment cannot replay an old command, even if the answer
            # changed in the catalogue while the specification stayed the same.
            await _reopened(unit, run.id, task.revision)
            await bindings.bind(
                IdempotencyEntry(key=key, fingerprint=fingerprint, result=ref(task))
            )
            await change.publish(
                pos,
                task,
                now,
                cursor=next(iter(restart)),
                timer=None,
                waiting=None,
                attempt=1,
                problem=None,
            )
            return True

    async def acquire(self, run: Ref, holder: str) -> Lease:
        """Acquire a new generation at the immutable run anchor."""
        async with self._write(self._service(run), "acquire", run) as change:
            pos = await read(change.unit, run)
            if pos.operation.status in CLOSED:
                raise StorageConflict("The run has ended.")
            if pos.run.timer:
                timer = await (await change.unit.repository(WorkflowTimer)).get(pos.run.timer)
                if self.access.clock.now() < min(timer.due, pos.run.deadline) and await _suspended(
                    change.unit, timer
                ):
                    raise StorageConflict("The run is still suspended.")
            if pos.run.pipeline_digest != self.pipeline:
                conflict = StorageConflict("Incompatible pipeline.")
                setattr(conflict, _PIPELINE_MISMATCH, True)
                raise conflict
            lease = await (await change.unit.leases()).acquire(
                run, holder, self.options.lease_seconds
            )
            await (await workflow_data(change.unit)).leased_until(run, lease.expires_at)
            change.records.append(ref(pos.run))
            await change.audit()
            return lease

    async def renew(self, lease: Lease) -> Lease:
        """An expired or superseded holder cannot renew, even inside the refresh interval."""
        run = lease.resource
        async with self._write(self._service(run), "renew", run) as change:
            await require_lease(change.unit, lease)
            age = (
                self.options.lease_seconds
                - (lease.expires_at - self.access.clock.now()).total_seconds()
            )
            if age < self.options.renew_seconds:
                return lease
            updated = await (await workflow_data(change.unit)).renew(
                lease, self.options.lease_seconds
            )
            await (await workflow_data(change.unit)).leased_until(run, updated.expires_at)
            change.records.append(run)
            await change.audit()
            return updated

    async def _admit(self, context: RequestContext, run: Ref, lease: Lease) -> tuple[Position, int]:
        if lease.resource != run:
            raise StorageConflict("Wrong run lease.")
        async with self.access.open(context, "resume", run, write=False) as (unit, _):
            await require_lease(unit, lease)
            pos = await read(unit, run)
            if pos.operation.status in CLOSED or pos.run.pipeline_digest != self.pipeline:
                raise StorageConflict("Closed run or incompatible pipeline.")
            if pos.run.timer is not None:
                timer = await (await unit.repository(WorkflowTimer)).get(pos.run.timer)
                if self.access.clock.now() < min(timer.due, pos.run.deadline) and await _suspended(
                    unit, timer
                ):
                    raise StorageConflict("The run is still suspended.")
            return pos, await _epoch(unit, run.id)

    async def resume(self, context: RequestContext, run: Ref, lease: Lease) -> Operation:
        operation, _ = await self.advance(context, run, lease)
        return operation

    async def advance(
        self, context: RequestContext, run: Ref, lease: Lease
    ) -> tuple[Operation, bool]:
        """Return the committed operation and whether the driver must yield."""
        try:
            pos, epoch = await self._admit(context, run, lease)
            if (
                lease.expires_at - self.access.clock.now()
            ).total_seconds() <= self.options.lease_seconds - self.options.renew_seconds:
                lease = await self.renew(lease)
            return await self._resume(pos, run, lease, epoch)
        except anyio.get_cancelled_exc_class():
            # Hand back our generation only. A completed publication released its
            # own fence and a later holder must never be displaced by shutdown.
            # The interrupted asyncio task is still cancelling. Policy correctly
            # refuses new writes on it, so a bounded child owns this cleanup.
            with anyio.move_on_after(self.options.renew_seconds, shield=True):
                async with anyio.create_task_group() as group:
                    group.start_soon(self._relinquish, run, lease)
            raise

    async def _relinquish(self, run: Ref, lease: Lease) -> None:
        try:
            async with self._write(self._service(run), "release", run) as change:
                await (await change.unit.leases()).release(lease)
                await (await workflow_data(change.unit)).leased_until(run, self.access.clock.now())
                change.records.append(run)
                await change.audit()
        except StorageConflict:
            # Publication or another worker already changed the fence.
            return

    async def _resume(
        self, pos: Position, run: Ref, lease: Lease, epoch: int
    ) -> tuple[Operation, bool]:
        stage = self.stages[pos.run.cursor]
        if stage.prepare is not None:
            stage = replace(
                stage, iteration=stage.iteration + pos.task.specification.revision - 1 + epoch
            )
        iteration = stage.iteration
        if stage.resume_question:
            stage = replace(stage, iteration=iteration * 2 + int(pos.run.waiting is not None))
        key = digest([run.tenant, run.id, stage.name, stage.iteration])
        service = self._service(run)
        ctx = await self.access.requester(run, lease, pos.run, key)
        try:
            if stage.prepare is not None and self.access.clock.now() < pos.run.deadline:
                # Service calls own their own transactions. Admit before any call,
                # then confirm the lease, position and policy again at publication.
                async with self.access.open(ctx, "stage", run, write=False) as (unit, _):
                    await require_lease(unit, lease)
                    if await read(unit, run) != pos:
                        raise StorageConflict("Run changed before preparation.")
                expires = min(
                    pos.run.deadline,
                    self.access.clock.now() + timedelta(seconds=self.options.stage_seconds),
                )
                try:
                    with anyio.fail_after(self.options.stage_seconds):
                        publish = await stage.prepare(
                            Invocation(ctx, pos.task, pos.run, lease, iteration)
                        )
                    if self.access.clock.now() >= expires:
                        raise OperationTimeout("Stage deadline expired.")
                except StorageError:
                    raise
                except Exception as exc:
                    # The normal failure/timeout classifier runs under the fence.
                    async def failed(step: Step, problem: Exception = exc) -> Advance:
                        raise problem

                    publish = failed
                stage = replace(stage, apply=publish)
            async with self._write(ctx, "stage", run) as change:
                op, suspended = await self._step(change, pos, lease, stage, None)
        except PolicyDenied as exc:
            # A revoked requester cannot author a revision. Record the stop as coordinator.
            async with self._write(service, "stop", run) as change:
                op, suspended = await self._step(change, pos, lease, stage, exc)
        self.barrier("committed", ref(op))
        return op, suspended

    async def _step(
        self, change: Changes, pos: Position, lease: Lease, stage: Stage, failure: EAIEFError | None
    ) -> tuple[Operation, bool]:
        unit = change.unit
        row = pos.run
        run = anchor(row)
        await require_lease(unit, lease)
        if await read(unit, run) != pos:
            raise StorageConflict("Run changed after admission.")
        clock = self.access.clock
        task = pos.task
        now = clock.now()
        if now >= row.deadline:
            failure = OperationTimeout("Task deadline expired.")
        if row.timer:
            old_timer = await change.timer(row, "fired" if failure is None else "cancelled")
            if old_timer and old_timer.kind == "human":
                question = await (await unit.repository(HumanStep)).get(old_timer.target)
                answer = await (await unit.idempotency("workflow." + question.kind)).lookup(
                    question.id
                )
                await change.revise(
                    question,
                    state="answered" if answer else "expired",
                    answer=answer.result if answer else None,
                )
        if task.state == TaskState.RETRY_WAIT and failure is None:
            task = await change.move(task, run, TaskState.ENRICHING)
        result = Advance()
        if failure is None:
            try:
                async with unit.savepoint():
                    await require_lease(unit, lease)
                    with anyio.fail_after(self.options.stage_seconds):
                        result = await stage.apply(
                            Step(unit, change.context, task, row, lease.fence)
                        )
                    if clock.now() >= min(
                        row.deadline, now + timedelta(seconds=self.options.stage_seconds)
                    ):
                        raise OperationTimeout("Stage deadline expired.")
                    self._validate(row, result)
                    # The replan shape is validated outside the stage-failure
                    # classifier. An invalid response must roll the step back.
                    if result.state is not None and not result.replan:
                        transition("task", task.state, result.state)
                        if task.state == "blocked" and result.state == "partial":
                            raise InvalidValue("A blocked run must first be resumed.")
            except StorageError:
                raise
            except EAIEFError as exc:
                failure = exc
            except TimeoutError:
                failure = OperationTimeout("Stage deadline expired.")
            except Exception as exc:
                # Log a correlation key and the error class only. Tracebacks, exception
                # arguments and even user-defined class names may contain stage data.
                kind = next(
                    (
                        base.__name__
                        for base in type(exc).__mro__
                        if vars(builtins).get(base.__name__) is base
                    ),
                    "Exception",
                )
                logging.getLogger(__name__).error(
                    "Stage failed. run=%s cursor=%d attempt=%d error=%s",
                    run.id,
                    row.cursor,
                    row.attempt,
                    kind,
                )
                failure = EAIEFError("Stage failed.")
        await require_lease(unit, lease)
        due = clock.now()
        cursor = row.cursor + 1
        attempt = 1
        outcome: Literal["retry", "waiting", "failed", "completed", "advanced"]
        wait = None
        if failure is not None:
            result = Advance()
            retryable = failure.problem_details().get("retryable") is True
            if retryable and task.state == "enriching" and row.attempt <= self.options.retries:
                task = await change.move(task, run, TaskState.RETRY_WAIT)
                cursor, attempt = row.cursor, row.attempt + 1
                wait = self.options.retry_seconds
                outcome = "retry"
            else:
                reason = (
                    "deadline"
                    if isinstance(failure, OperationTimeout)
                    else ("retry_exhausted" if retryable else "stage_failure")
                )
                result = await self._ending(change, pos)
                task = await change.stop(task, run, reason)
                outcome = "failed"
        else:
            disposition = stage.settles is not None and task.state in (
                TaskState.RECONCILING,
                TaskState.VALIDATING,
            )
            status = await self._pending_disposition(unit, pos) if disposition else None
            # A replan with no state starts a new iteration of an enriching task (229.31).
            if result.replan and result.state not in (None, TaskState.ENRICHING):
                if (
                    stage.settles is None
                    or result != Advance(TaskState.VALIDATING, outputs=result.outputs, replan=True)
                    or stage.after_answer is None
                ):
                    raise InvalidValue("A replan requires a configured earlier stage.")
                task = await change.reverse_mismatch(task, run, result, status)
            else:
                if status is not None:
                    if status.settled is None:
                        raise StorageConflict("The execution requires reconciliation.")
                    if result.outputs and result.outputs != (status.settled,):
                        raise StorageConflict("The settled execution changed.")
                    if (
                        status.original.state == "compensated"
                        or status.settled[0].id != status.original.id
                    ):
                        if result.state != TaskState.BLOCKED or not result.outputs:
                            raise StorageConflict("A reversed action cannot be delivered.")
                    change.records.append(status.settled[0])
                if result.state is not None:
                    task = await change.move(
                        task,
                        run,
                        result.state,
                        result.reason,
                        result.outcome,
                        delivery=result.delivery,
                        review=result.review,
                        specification=result.specification,
                        mode=result.mode,
                    )
            if result.replan:
                if stage.after_answer is None or task.state != TaskState.ENRICHING:
                    raise InvalidValue("A replan requires a configured earlier stage.")
                cursor = stage.after_answer
                await _reopened(unit, run.id, task.revision)
            elif stage.resume_question and result.human:
                cursor = row.cursor
            elif result.specification is not None and stage.after_answer is not None:
                cursor = stage.after_answer
            wait = result.wait_seconds
            if result.human:
                await change.save(result.human)
            outcome = (
                "waiting" if wait or result.human else "completed" if result.outcome else "advanced"
            )
        step = await change.save(
            StageCheckpoint(
                **change.metadata(StageCheckpoint),
                run=run,
                stage=stage.name,
                iteration=stage.iteration,
                attempt=row.attempt,
                sequence=row.revision,
                fence=lease.fence,
                inputs=((ref(pos.task), pos.task.digest),),
                outputs=((ref(task), task.digest), *result.outputs),
                events=(*change.events, *result.events),
                outcome=outcome,
                next_stage=self.stages[cursor].name
                if outcome not in ("failed", "completed")
                else None,
            )
        )
        await (await workflow_data(unit)).checkpoint(step)
        if stage.prepare is not None and outcome in ("completed", "advanced", "waiting"):
            index = await unit.idempotency("workflow.stage")
            await index.bind(
                IdempotencyEntry(
                    key=digest([run.id, stage.name, stage.iteration]),
                    fingerprint=step.digest,
                    result=ref(step),
                )
            )
        timer = None
        if task.state == TaskState.BLOCKED:
            due = row.deadline
            timer = await change.save(
                WorkflowTimer(
                    **change.metadata(WorkflowTimer),
                    run=run,
                    target=ref(step),
                    due=due,
                    generation=row.revision,
                    kind="deadline",
                    state="pending",
                )
            )
        elif wait or result.human:
            due = (
                result.human.expires_at
                if result.human
                else min(row.deadline, due + timedelta(seconds=wait or 0))
            )
            timer = await change.save(
                WorkflowTimer(
                    **change.metadata(WorkflowTimer),
                    run=run,
                    target=ref(result.human) if result.human else ref(step),
                    due=due,
                    generation=row.revision,
                    kind="human" if result.human else "retry" if outcome == "retry" else "wake",
                    state="pending",
                )
            )
        op = await change.publish(
            pos,
            task,
            due,
            cursor=cursor,
            attempt=attempt,
            waiting=timer.target if timer else None,
            timer=ref(timer) if timer else None,
            problem=failure.code if failure else None,
        )
        self.barrier("publishing", ref(step))
        await (await unit.leases()).release(lease)
        return op, timer is not None or task.state == TaskState.BLOCKED

    def _validate(self, row: WorkflowRun, result: Advance) -> None:
        last = row.cursor + 1 == len(self.stages)
        if (
            last != (result.state in ("completed", "partial"))
            or (
                result.human is not None
                and (
                    last
                    or result.wait_seconds is not None
                    or result.human.run != anchor(row)
                    or result.human.task.id != row.task.id
                    or result.human.state != "open"
                    or result.human.expires_at <= self.access.clock.now()
                    or result.human.expires_at > row.deadline
                )
            )
            or (
                result.specification is not None
                and (row.waiting is None or result.state != TaskState.ENRICHING)
            )
            or (result.mode is not None and result.state is None)
            or (result.reason is not None and result.state != TaskState.BLOCKED)
            or last != (result.outcome is not None)
            or (result.state == "completed") != (result.outcome == "released")
            or result.state in ("cancelled", "failed", "archived", "retry_wait")
            or (result.wait_seconds is not None and (last or result.wait_seconds <= 0))
        ):
            raise InvalidValue("Invalid workflow stage result.")

    async def _discover(self, ctx: RequestContext, target: Ref, limit: int) -> DuePage | None:
        after, upper = self._positions.get(ctx.tenant, (None, None))
        async with self.access.open(ctx, "recover", target, write=False) as (unit, _):
            data = await workflow_data(unit)
            now = self.access.clock.now()
            page = await data.due_page(now, limit, after=after, upper=upper)
            if page is None and after is not None:
                # The remaining keys vanished. Wrap once, before charging any attempt.
                page = await data.due_page(now, limit, after=None, upper=None)
            return page

    async def tick(
        self, holder: str, *, sweep: Callable[[RequestContext, int], Awaitable[None]] | None = None
    ) -> Tick:
        """Rotate tenants and cap attempts, including lost claims, on every recovery pass."""
        parents = _sweeps.get()
        if self._active_sweep is not None and self._active_sweep in parents:
            raise ConfigurationError("Cannot start recovery inside a sweep on the same engine.")
        # Independent callers queue. A child that outlives this sweep keeps only a stale marker.
        async with self._tick_lock:
            self._active_sweep = object()
            token = _sweeps.set((*parents, self._active_sweep))
            try:
                return await self._tick(holder, sweep)
            finally:
                _sweeps.reset(token)
                self._active_sweep = None

    async def _tick(
        self, holder: str, sweep: Callable[[RequestContext, int], Awaitable[None]] | None
    ) -> Tick:
        processed = []
        failed = []
        refusals: list[tuple[str, str | None, str]] = []
        remaining = self.options.tick_limit
        services = self.access.coordinators
        start = self._rotation
        for offset, ctx in enumerate(services[start:] + services[:start]):
            target = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
            self._rotation = (start + offset + 1) % len(services)
            limit = min(remaining, self.options.tenant_limit)
            try:
                if sweep is not None:
                    await sweep(ctx, limit)
                page = await self._discover(ctx, target, limit)
            except EAIEFError as exc:
                failed.append((target, exc.code))
                refusals.append((ctx.tenant, None, exc.code))
                page = None
            else:
                if page is None:
                    self._positions.pop(ctx.tenant, None)
            if page is None:
                remaining -= 1
                if not remaining:
                    break
                continue
            for index, (key, run) in enumerate(page.entries, 1):
                remaining -= 1
                # Charge even a refused claim. A lease or stage may move the stored key.
                short_end = len(page.entries) < limit and index == len(page.entries)
                if key == page.upper or short_end:
                    self._positions.pop(ctx.tenant, None)
                else:
                    self._positions[ctx.tenant] = key, page.upper
                try:
                    lease = await self.acquire(run, holder)
                except EAIEFError as exc:
                    failed.append((run, exc.code))
                    reason = (
                        "incompatible-pipeline"
                        if getattr(exc, _PIPELINE_MISMATCH, False)
                        else exc.code
                    )
                    refusals.append((run.tenant, run.id, reason))
                    continue
                try:
                    await self.resume(ctx, run, lease)
                    processed.append(run)
                except EAIEFError as exc:
                    failed.append((run, exc.code))
            if not remaining:
                break
        return Tick(tuple(processed), tuple(failed), tuple(refusals))

    async def serve(self, holder: str, stop: anyio.Event) -> None:
        """Recover on startup and then at bounded intervals until shutdown."""
        while not stop.is_set():
            await self.tick(holder)
            with anyio.move_on_after(self.options.tick_seconds):
                await stop.wait()
