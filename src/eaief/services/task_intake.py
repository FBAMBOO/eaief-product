"""Governed intake before the first task revision exists."""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any, Literal

from eaief.kernel.canonical import digest
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    EAIEFError,
    InvalidValue,
    PolicyDenied,
    StorageConflict,
    StorageError,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    AdapterManifest,
    CreateTask,
    Event,
    IdempotencyEntry,
    ModeDecision,
    Operation,
    OriginalPrompt,
    RequestEnvelope,
    Revision,
    RevisionNotice,
    StageCheckpoint,
    Task,
    TaskSpecification,
    TaskState,
    WorkflowRun,
)
from eaief.ports import SecurityUnit
from eaief.ports.storage import require_lease
from eaief.ports.workflow_storage import workflow_data
from eaief.services.budget import CallBudget
from eaief.services.requirements import Requirements
from eaief.services.requirements.intake import specification
from eaief.services.requirements.store import reference
from eaief.services.requirements.task_inputs import bind_prompt
from eaief.services.workflow import WorkflowAccess


@dataclass(frozen=True)
class Intake:
    run: Ref
    task: Ref
    operation: Ref
    request: Ref
    # True only for the call whose transaction wrote the RUN-01 and RUN-02 checkpoints.
    fresh: bool = field(default=False, compare=False)


_ORDER = (ControlMode.AGENT_AUTONOMOUS, ControlMode.HYBRID, ControlMode.EAIEF_CONTROLLED)


@dataclass(frozen=True)
class Selection:
    effective: ControlMode | None
    reason: Literal["requested", "degraded", "below_minimum", "unsupported"]
    declared: tuple[ControlMode, ...]


def select_mode(
    requested: ControlMode,
    minimum: ControlMode,
    declarations: Iterable[tuple[ControlMode, ...]],
    *,
    current: ControlMode | None = None,
) -> Selection:
    """Use the intersection. A late risk check cannot silently upgrade an active task."""
    adapters = tuple(declarations)
    if not adapters:
        raise ConfigurationError("A pipeline needs declared adapter capabilities.")
    declared = tuple(mode for mode in _ORDER if all(mode in modes for modes in adapters))
    lower = _ORDER.index(minimum)
    upper = min(_ORDER.index(requested), _ORDER.index(current or requested))
    if upper < lower:
        return Selection(None, "below_minimum", declared)
    for mode in reversed(_ORDER[lower : upper + 1]):
        if mode in declared:
            return Selection(mode, "requested" if mode == requested else "degraded", declared)
    return Selection(None, "unsupported", declared)


def address(kind: str, row: Revision) -> Ref:
    return Ref(kind, row.id, row.revision, row.tenant)


class TaskIntake:
    """One create binding owns the intake, including cancellation and pre-task failure."""

    def __init__(
        self,
        access: WorkflowAccess,
        requirements: Requirements,
        *,
        lease_seconds: int,
        task_seconds: int,
        pipeline_digest: str,
        minimum: ControlMode,
        manifest: Ref,
    ) -> None:
        if access.store is not requirements.policy.store or min(lease_seconds, task_seconds) <= 0:
            raise ConfigurationError("Intake needs a shared store and positive bounds.")
        self.access, self.requirements = access, requirements
        self.lease_seconds, self.task_seconds = lease_seconds, task_seconds
        self.pipeline_digest = pipeline_digest
        self.minimum = minimum
        self.manifest = manifest

    def _meta(self, ctx: RequestContext, model: type[Revision]) -> dict[str, Any]:
        return dict(
            id=self.access.ids.new(model.prefix),
            tenant=ctx.tenant,
            revision=1,
            created_by=ctx.principal,
            created_at=self.access.clock.now(),
        )

    def _fingerprint(
        self,
        command: CreateTask,
        prompt: OriginalPrompt,
        envelope: RequestEnvelope,
        spec: TaskSpecification | None,
    ) -> str:
        # A Revision digest deliberately excludes identity, revision and author.
        return digest(
            [
                self.pipeline_digest,
                *[
                    row.model_dump(mode="json") if row is not None else None
                    for row in (command, prompt, envelope, spec)
                ],
            ]
        )

    async def _current(
        self, unit: SecurityUnit, ctx: RequestContext, intake: Intake
    ) -> tuple[WorkflowRun, Operation]:
        current = await (await workflow_data(unit)).head(intake.run)
        run = await (await unit.repository(WorkflowRun)).get(current)
        operation = await (await unit.repository(Operation)).get(run.operation)
        if (
            run.principal != ctx.principal
            or run.task.id != intake.task.id
            or operation.id != intake.operation.id
            or operation.run != intake.run
            or run.pipeline_digest != self.pipeline_digest
        ):
            raise StorageConflict("The intake binding changed.")
        command = await (await unit.repository(CreateTask)).get(operation.command)
        if command.request != intake.request:
            raise StorageConflict("The intake request changed.")
        return run, operation

    async def begin(
        self,
        ctx: RequestContext,
        command: CreateTask,
        prompt: OriginalPrompt,
        envelope: RequestEnvelope,
        spec: TaskSpecification | None,
    ) -> Intake:
        if (
            any(
                row.tenant != ctx.tenant or row.created_by != ctx.principal or row.revision != 1
                for row in (command, prompt, envelope)
            )
            or command.request != reference(envelope)
            or command.prompt != reference(prompt)
            or envelope.prompt != command.prompt
            or (envelope.principal, envelope.control_mode, envelope.trace_id, envelope.purpose)
            != (ctx.principal, ctx.control_mode, ctx.trace_id, ctx.purpose)
            or any(
                c.tenant == ctx.tenant and c.principal == ctx.principal
                for c in self.access.coordinators
            )
        ):
            raise InvalidValue("Intake must match the authenticated request.")
        key = digest([ctx.principal, command.idempotency_key])
        fingerprint = self._fingerprint(command, prompt, envelope, spec)
        async with self.access.open(ctx, "create", command.request, write=True) as (unit, decision):
            bindings = await unit.idempotency("workflow.create")
            prior = await bindings.lookup(key)
            if prior is not None:
                if prior.fingerprint != fingerprint:
                    raise StorageConflict("This create key has other arguments.")
                known = await (await unit.repository(WorkflowRun)).get(prior.result)
                return Intake(prior.result, known.task, known.operation, command.request)
            task = Ref("task", self.access.ids.new("tsk"), 1, ctx.tenant)
            run = Ref("other_registered", self.access.ids.new("wfr"), 1, ctx.tenant)
            operation = Operation(
                **self._meta(ctx, Operation),
                command=reference(command),
                task=task,
                run=run,
                status="pending",
            )
            operation_ref = address("operation", operation)
            row = WorkflowRun(
                **(self._meta(ctx, WorkflowRun) | {"id": run.id}),
                task=task,
                principal=ctx.principal,
                trace_id=ctx.trace_id,
                pipeline_digest=self.pipeline_digest,
                deadline=self.access.clock.now() + timedelta(seconds=self.task_seconds),
                cursor=0,
                operation=operation_ref,
            )
            await bind_prompt(unit, ctx, task, prompt)
            await (await unit.repository(RequestEnvelope)).append(envelope, 0)
            await (await unit.repository(CreateTask)).append(command, 0)
            await (await unit.repository(Operation)).append(operation, 0)
            await (await unit.repository(WorkflowRun)).append(row, 0)
            data = await workflow_data(unit)
            await data.track(row, None)
            await bindings.bind(IdempotencyEntry(key=key, fingerprint=fingerprint, result=run))
            await (await unit.idempotency("workflow.task")).bind(
                IdempotencyEntry(key=task.id, fingerprint=fingerprint, result=run)
            )
            lease = await (await unit.leases()).acquire(run, ctx.request_id, self.lease_seconds)
            records = [run, operation_ref, reference(command), command.request, command.prompt]
            for sequence, before, after in ((1, command, prompt), (2, prompt, envelope)):
                checkpoint = StageCheckpoint(
                    **self._meta(ctx, StageCheckpoint),
                    run=run,
                    stage=f"RUN-{sequence:02}",
                    iteration=0,
                    attempt=1,
                    sequence=sequence,
                    fence=lease.fence,
                    inputs=((reference(before), before.digest),),
                    outputs=((reference(after), after.digest),),
                    events=(),
                    outcome="advanced",
                    next_stage=f"RUN-{sequence + 1:02}",
                )
                await (await unit.repository(StageCheckpoint)).append(checkpoint, 0)
                await data.checkpoint(checkpoint)
                records.append(reference(checkpoint))
            cursor = WorkflowRun(
                id=row.id,
                revision=2,
                tenant=ctx.tenant,
                created_by=ctx.principal,
                created_at=self.access.clock.now(),
                principal=row.principal,
                task=row.task,
                trace_id=row.trace_id,
                pipeline_digest=row.pipeline_digest,
                cursor=1,
                operation=operation_ref,
                deadline=row.deadline,
            )
            await (await unit.repository(WorkflowRun)).append(cursor, 1)
            await data.track(cursor, None)
            records.append(reference(cursor))
            await require_lease(unit, lease)
            await (await unit.leases()).release(lease)
            await self.access.record(unit, ctx, decision, tuple(records))
            return Intake(run, task, operation_ref, command.request, fresh=True)

    async def finish(
        self,
        ctx: RequestContext,
        intake: Intake,
        *,
        spec: TaskSpecification | None,
        budget: CallBudget | None = None,
        cancel: bool = False,
    ) -> Operation:
        action = "cancel" if cancel else "create"
        async with self.access.open(ctx, action, intake.run, write=False) as (unit, _):
            run, prior = await self._current(unit, ctx, intake)
            if run.revision != 2:
                return prior
            envelope = await (await unit.repository(RequestEnvelope)).get(intake.request)
            prompt = await (await unit.repository(OriginalPrompt)).get(envelope.prompt)
            installed = await (await unit.repository(AdapterManifest)).get(self.manifest)
            selection = select_mode(envelope.control_mode, self.minimum, (installed.control_modes,))
            command = await (await unit.repository(CreateTask)).get(prior.command)
            binding = await (await unit.idempotency("workflow.create")).lookup(
                digest([ctx.principal, command.idempotency_key])
            )
            if binding is None or binding.fingerprint != self._fingerprint(
                command, prompt, envelope, spec
            ):
                raise StorageConflict("The create arguments changed.")
        outcome: Literal["cancelled", "failed", "running"] = "cancelled" if cancel else "running"
        failure = "cancelled" if cancel else None
        resolved = None
        if not cancel:
            child = replace(ctx, request_id=digest([intake.run.id, "RUN-03", 0]))
            try:
                if selection.effective is None:
                    raise PolicyDenied("The configured minimum control mode cannot be met.")
                if spec is not None:

                    async def initial(unit: SecurityUnit) -> TaskSpecification:
                        position, status = await self._current(unit, ctx, intake)
                        if (
                            position != run
                            or status.status != "pending"
                            or self.access.clock.now() >= position.deadline
                        ):
                            raise StorageConflict("The intake is no longer pending.")
                        return spec

                    resolved = await self.requirements.specifications.submit_bound(
                        child, intake.task, binding.fingerprint, initial, initial=True
                    )
                elif budget is not None:
                    resolved = await self.requirements.specifications.from_prompt(
                        child, intake.task, prompt, budget
                    )
                else:
                    raise ConfigurationError("A model-assisted task needs a budget.")
            except StorageError:
                raise
            except EAIEFError as error:
                failure, outcome = error.code, "failed"
        async with self.access.open(ctx, action, intake.run, write=True) as (unit, permit):
            row, old = await self._current(unit, ctx, intake)
            if row.revision != 2:
                return old
            now = self.access.clock.now()
            if now >= run.deadline and not cancel:
                outcome, failure, resolved = "failed", "operation-timeout", None
            refs: list[Ref] = []
            if not cancel:
                mode = ModeDecision(
                    **self._meta(ctx, ModeDecision),
                    task=intake.task,
                    requested=envelope.control_mode,
                    minimum=self.minimum,
                    declared=selection.declared,
                    effective=selection.effective,
                    stage="RUN-03",
                    reason=selection.reason,
                    manifest=self.manifest,
                )
                await (await unit.repository(ModeDecision)).append(mode, 0)
                refs.append(reference(mode))
                if resolved is not None:
                    if await specification(unit, intake.task) != resolved:
                        raise StorageConflict("The specification was superseded.")
                    task = Task(
                        **(self._meta(ctx, Task) | {"id": intake.task.id}),
                        request=intake.request,
                        specification=reference(resolved),
                        state=TaskState.RECEIVED,
                        run=intake.run,
                        mode_decision=reference(mode),
                        effective_mode=mode.effective,
                    )
                    await (await unit.repository(Task)).append(task, 0)
                    event = Event(
                        **self._meta(ctx, Event),
                        source="urn:eaief:workflow",
                        subject=task.id,
                        time=now,
                        type="eaief.task.received.v1",
                        data=RevisionNotice(
                            kind="revision",
                            record=intake.task,
                            evidence=(intake.request, task.specification),
                            reason="intake",
                        ),
                    )
                    await (await unit.outbox()).append(event)
                    refs.extend((intake.task, task.specification, address("event", event)))
            op = Operation(
                id=old.id,
                revision=2,
                tenant=ctx.tenant,
                created_by=ctx.principal,
                created_at=now,
                command=old.command,
                task=intake.task,
                run=intake.run,
                status=outcome,
                problem_code=failure,
            )
            await (await unit.repository(Operation)).append(op, 1)
            updated = WorkflowRun(
                id=row.id,
                revision=3,
                tenant=ctx.tenant,
                created_by=ctx.principal,
                created_at=now,
                principal=row.principal,
                task=row.task,
                trace_id=row.trace_id,
                pipeline_digest=row.pipeline_digest,
                cursor=2,
                operation=address("operation", op),
                deadline=row.deadline,
            )
            await (await unit.repository(WorkflowRun)).append(updated, 2)
            await (await workflow_data(unit)).track(updated, now if resolved else None)
            await self.access.record(
                unit, ctx, permit, (reference(updated), updated.operation, *refs)
            )
            return op
