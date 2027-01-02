"""Authorized embedded operations over the same durable workflow as recovery."""

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from importlib.metadata import distribution
from typing import Any, Protocol, cast, runtime_checkable

import anyio
from pydantic import JsonValue

from eaief.kernel.canonical import digest
from eaief.kernel.clock import SystemClock
from eaief.kernel.config import Settings as Settings
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    OperationTimeout,
    PolicyDenied,
    StorageConflict,
)
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import (
    AdapterManifest,
    BudgetQuantity,
    CancelTask,
    ClarifyTask,
    ContextBlock,
    CreateTask,
    DecideReview,
    EvaluateGate,
    JsonObject,
    Lease,
    ModeDecision,
    ModelObservation,
    Operation,
    OriginalPrompt,
    ProjectContext,
    ReleaseResult,
    RequestEnvelope,
    ResumeTask,
    ReviewDecision,
    RunTask,
    StageCheckpoint,
    SufficiencyReport,
    Task,
    TaskSpecification,
    TaskState,
    WorkflowRun,
)
from eaief.model.context_address import context_ref
from eaief.ports.adapters import PolicyEngine, WorkflowEngine
from eaief.ports.context_call import ContextProvider
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.storage import SecurityUnit, require_lease
from eaief.ports.workflow import Advance as Advance
from eaief.ports.workflow import Invocation, Publish, Stage, Step
from eaief.ports.workflow_storage import dispatch_status, proposed_action, workflow_data
from eaief.services.budget import BudgetedCalls, CallBudget
from eaief.services.knowledge.learning import scheduling
from eaief.services.knowledge.propagation import ACTION as NOTICE_ACTION
from eaief.services.knowledge.propagation import NoticeSettings, Propagation
from eaief.services.policy import Enforcement as Enforcement
from eaief.services.requirements import Enrichment
from eaief.services.requirements.profiles import select_profile
from eaief.services.requirements.publication import PublishedGate, latest_gate
from eaief.services.requirements.store import reference
from eaief.services.task_actions import DISPATCH_STAGE, ActionSettings, ActionSteps
from eaief.services.task_clarification import Clarifications, close_clarification
from eaief.services.task_intake import TaskIntake, select_mode
from eaief.services.task_knowledge import ROUTED, outstanding, reevaluation
from eaief.services.task_review import Reviews, close_review
from eaief.services.task_settlement import disposition
from eaief.services.task_spans import StageSpans, error_outcome
from eaief.services.verification.gate import DeliveryGate
from eaief.services.verification.read import DeliveryView
from eaief.services.workflow import WorkflowAccess


@runtime_checkable
class _Options(Protocol):
    tick_seconds: int
    tenant_limit: int
    lease_seconds: int
    task_seconds: int

    def bind(self, access: WorkflowAccess, stages: tuple[Stage, ...]) -> "_Local": ...


@runtime_checkable
class _RecoveryReport(Protocol):
    """Optional sweep observations in attempt order, with a missing run for discovery."""

    @property
    def acquisition_refusals(self) -> tuple[tuple[str, str | None, str], ...]: ...


class _Local(WorkflowEngine, Protocol):
    pipeline: str

    async def tick(
        self, holder: str, *, sweep: Callable[[RequestContext, int], Awaitable[None]]
    ) -> object: ...

    async def acquire(self, run: Ref, holder: str) -> Lease: ...

    async def reopen(self, context: RequestContext, run: Ref, command: ResumeTask) -> bool: ...

    async def advance(
        self, context: RequestContext, run: Ref, lease: Lease
    ) -> tuple[Operation, bool]: ...


@dataclass(frozen=True)
class Runtime:
    """Host configuration for one installed analysis pipeline. No implicit model.

    `Tasks.serve` runs the knowledge notice pass with the `notices` settings, under one of
    `notice_contexts` per served tenant or, when none are given, under the workflow coordinators.
    That principal needs a permit for `knowledge.notice.apply`.
    """

    settings: Settings
    location: str
    adapter: Ref
    manifest: Ref
    access: WorkflowAccess
    options: Mapping[str, JsonValue]
    delivery: DeliveryGate
    calls: BudgetedCalls
    model: ContextProvider
    enrichment: Enrichment
    minimum: ControlMode
    label: str
    rounds: int
    bounds: tuple[BudgetQuantity, ...]
    reviewer: RequestContext
    review_seconds: int
    clarification_seconds: int
    close_seconds: int
    workflow: str = "local"
    actions: ActionSettings | None = None
    telemetry: str = "logging"
    telemetry_seconds: float = 1.0
    notices: NoticeSettings = field(default_factory=NoticeSettings)
    notice_contexts: tuple[RequestContext, ...] = ()


def terminal(name: str, publish: Publish) -> Publish:
    """RUN-21 keeps its terminal operation and schedules learning in the same transaction."""
    return scheduling(publish) if name == "RUN-21" else publish


@asynccontextmanager
async def installation(
    settings: Settings, location: str, configure: Callable[[Enforcement], Awaitable[Runtime]]
) -> AsyncIterator[Runtime]:
    """Open the installed SQL store and built-in policy for one host configuration."""
    if not location.strip():
        raise ConfigurationError("Provide an explicit store location.")
    entries = tuple(distribution("eaief").entry_points.select(group="eaief.storage", name="open"))
    if len(entries) != 1:
        raise ConfigurationError("Install exactly one storage entry point.")
    (entry,) = entries
    plugin = discover_plugins("eaief.policy").get("builtin")
    if plugin is None:
        raise ConfigurationError("The built-in policy engine is unavailable.")
    factory = plugin.factory
    clock = SystemClock()
    async with entry.load()(location, clock) as store:
        policy = Enforcement(store, clock, lambda: cast(PolicyEngine, factory({})))
        config = await configure(policy)
        if (
            config.location != location
            or config.settings != settings
            or config.delivery.policy is not policy
        ):
            raise ConfigurationError("Use the selected store, policy and settings throughout.")
        yield config


@dataclass(frozen=True)
class TaskView:
    task: Task
    operation: Operation
    waiting: Ref | None
    modes: tuple[ModeDecision, ...]
    gaps: tuple[Ref, ...]
    pending_execution: Ref | None = None


async def _close(step: Step) -> Advance:
    raise InvalidValue("The workflow requires service preparation.")


# Stages that may return a task to RUN-05: an answer, a replan, or a knowledge re-evaluation.
RETURNS = frozenset({*ROUTED, "RUN-17"})
REFUSED_PASS = "eaief.knowledge.notice.refused"
REFUSED_ACQUISITION = "eaief.workflow.acquire.refused"
_REFUSAL_LIMIT = 100


@dataclass(frozen=True)
class _Reevaluated:
    """RUN-05's result, with the last notice position it closes when it publishes."""

    advance: Advance
    through: int


def _task(row: WorkflowRun) -> Ref:
    return Ref("task", row.task.id, 1, row.tenant)


async def _result(
    unit: SecurityUnit, row: WorkflowRun, name: str, iteration: int
) -> StageCheckpoint:
    stored = await (await unit.idempotency("workflow.stage")).lookup(
        digest([row.id, name, iteration])
    )
    if stored is None:
        raise StorageConflict("Required stage output unavailable.")
    checkpoint = await (await unit.repository(StageCheckpoint)).get(stored.result)
    if (
        checkpoint.digest != stored.fingerprint
        or checkpoint.run != Ref("other_registered", row.id, 1, row.tenant)
        or checkpoint.stage != name
        or checkpoint.iteration != iteration
    ):
        raise StorageConflict("Required stage has changed.")
    # Each consumed result starts with the task anchor. Enrichment, proposal,
    # admission and final generation also require evidence before the last pair.
    minimum = {"RUN-08": 3, "RUN-14": 4, "RUN-15": 3, "RUN-18": 3}.get(name, 2)
    if len(checkpoint.outputs) < minimum:
        raise StorageConflict(
            "Inconsistent dispatch checkpoint."
            if name == DISPATCH_STAGE
            else "Inconsistent stage outputs."
        )
    return checkpoint


class Tasks:
    """Drive evidence-only work through the requirements, context and delivery services."""

    def __init__(
        self,
        config: Runtime,
        stages: tuple[str, ...],
        final: Callable[[str, str], Advance],
        *,
        spans: StageSpans,
    ) -> None:
        c = config
        self.config = c
        self.spans = spans
        self.actions = ActionSteps(c.access, c.actions) if c.actions else None
        self.access = c.access
        self.gate = c.delivery
        self.context = self.gate.reader.context
        self.requirements = self.context.requirements
        self.final = final
        if (
            (
                c.actions is not None
                and c.settings.control_mode != ControlMode.EAIEF_CONTROLLED
                and c.actions.agent is None
            )
            or not c.location.strip()
            or type(c.close_seconds) is not int
            or c.close_seconds <= 0
            or not c.label.strip()
            or type(c.rounds) is not int
            or c.rounds < 0
            or not c.bounds
            or c.model is None
            or c.adapter not in self.context.destinations
            or (
                c.actions is not None
                and (
                    c.actions.planner not in self.context.destinations
                    or self.context.destinations[c.actions.planner].output_schema is None
                )
            )
            or c.adapter.tenant != c.manifest.tenant
            or c.reviewer.tenant != c.manifest.tenant
            or type(c.review_seconds) is not int
            or c.review_seconds <= 0
            or self.gate.policy.store is not self.access.store
            or c.enrichment.gate is not self.requirements
            or c.calls.ledger is not c.enrichment.ledger
        ):
            raise ConfigurationError("Configure one coherent tenant and service pipeline.")
        plugin = discover_plugins("eaief.workflow").get(c.workflow)
        if plugin is None or not {"checkpoints", "leases", "timers", "resume", "cancel"} <= set(
            plugin.manifest.capabilities
        ):
            raise ConfigurationError("The workflow lacks a required capability.")
        options = plugin.factory(c.options)
        if not isinstance(options, _Options):
            raise ConfigurationError("The workflow cannot bind a stage driver.")
        self.clarifications = Clarifications(
            self.access, self.requirements, lifetime=c.clarification_seconds
        )
        self.reviews = Reviews(self.access, self.gate.reader)
        keepers = c.notice_contexts or self.access.coordinators
        if {k.tenant for k in keepers} != {k.tenant for k in self.access.coordinators}:
            raise ConfigurationError("Configure one notice context per served tenant.")
        self.notices = Propagation(self.gate.policy, keepers, c.notices)
        self._active: dict[anyio.CancelScope, anyio.Event] = {}
        self._closed = False
        self._interval = options.tick_seconds
        self._limit = options.tenant_limit
        self.stages = stages
        self.workflow = options.bind(
            self.access,
            tuple(
                Stage(
                    name,
                    "1",
                    _close,
                    prepare=self._prepare(name),
                    after_answer=stages.index("RUN-05") if name in RETURNS else None,
                    resume_question=name == "RUN-15",
                    settles=DISPATCH_STAGE if name == "RUN-17" else None,
                    proposal="RUN-14" if name == "RUN-17" else None,
                )
                for name in stages
            ),
        )
        self.intake = TaskIntake(
            self.access,
            self.requirements,
            lease_seconds=options.lease_seconds,
            task_seconds=options.task_seconds,
            pipeline_digest=self.workflow.pipeline,
            minimum=c.minimum,
            manifest=c.manifest,
        )

    @asynccontextmanager
    async def _work(self) -> AsyncIterator[None]:
        if self._closed:
            raise ConfigurationError("The engine has closed.")
        with anyio.CancelScope() as scope:
            done = anyio.Event()
            self._active[scope] = done
            try:
                yield
            finally:
                try:
                    await self.spans.flush()
                finally:
                    self._active.pop(scope)
                    done.set()
        if scope.cancelled_caught:
            raise OperationTimeout("Engine shutdown interrupted a stage.")

    async def close(self) -> None:
        self._closed = True
        workers = tuple(self._active.items())
        for scope, _ in workers:
            scope.cancel()
        try:
            with anyio.fail_after(self.config.close_seconds):
                for _, done in workers:
                    await done.wait()
        except TimeoutError:
            raise OperationTimeout("Worker shutdown exceeded the configured deadline.") from None

    async def _sweep(self, service: RequestContext, limit: int) -> None:
        tenant = Ref("other_registered", service.tenant, 1, service.tenant)
        await self.config.calls.ledger.sweep(
            replace(service, request_id=self.access.ids.new("req")), tenant, limit
        )

    async def _recover(self, holder: str) -> object:
        result = await self.workflow.tick(holder, sweep=self._sweep)
        if not isinstance(result, _RecoveryReport) or not result.acquisition_refusals:
            return result

        # The adapter has released its sweep lock. All tenants share one export budget.
        observed_at = self.access.clock.now()
        deadline = anyio.current_time() + self.config.telemetry_seconds
        groups: dict[str, list[tuple[str | None, str]]] = {}
        for tenant, run, reason in result.acquisition_refusals:
            groups.setdefault(tenant, []).append((run, reason))
        for service in self.access.coordinators:
            entries = groups.get(service.tenant)
            if not entries:
                continue
            # A failed scan precludes any claims in this tenant's one visit.
            discovery = entries[0][0] is None
            count = 0 if discovery else len(entries)
            attributes = JsonObject(
                {
                    "phase": "discover" if discovery else "acquire",
                    "count": count,
                    "refused": [
                        {"run": run, "reason": reason} for run, reason in entries[:_REFUSAL_LIMIT]
                    ],
                    "truncated": len(entries) > _REFUSAL_LIMIT,
                }
            )
            await self.gate.policy.warn(
                service,
                REFUSED_ACQUISITION,
                attributes,
                deadline=deadline,
                observed_at=observed_at,
                value=count,
            )
        return result

    async def recover(self) -> object:
        async with self._work():
            return await self._recover(self.access.ids.new("req"))

    async def serve(self) -> None:
        """Recover on startup and on each configured tick until the host closes.

        The knowledge notice pass runs beside the recovery sweeps on its own interval, so a long
        stage does not hold it back. This is its caller in production (251.4): a deployment that
        only calls `recover` also calls `notices.tick`.
        """
        try:
            async with self._work():
                try:
                    async with anyio.create_task_group() as group:
                        scope = group.cancel_scope
                        group.start_soon(self._serve_notices)
                        holder = self.access.ids.new("req")
                        while not self._closed:
                            await self._recover(holder)
                            await self.spans.flush()
                            await anyio.sleep(self._interval)
                        scope.cancel()
                except BaseExceptionGroup as failures:
                    raise failures.exceptions[0] from None
        except OperationTimeout:
            if not self._closed:
                raise

    async def _serve_notices(self) -> None:
        """A refusal is in the audit already; the operator hears of each one as well."""
        while not self._closed:
            applied = await self.notices.tick()
            for keeper in self.notices.contexts:
                for code in applied.failed.get(keeper.tenant, ()):
                    if code == PolicyDenied.code:
                        about = JsonObject({"action": NOTICE_ACTION, "principal": keeper.principal})
                        await self.gate.policy.warn(keeper, REFUSED_PASS, about)
            await anyio.sleep(self.config.notices.interval_seconds)

    def _prepare(self, name: str) -> Callable[[Invocation], Awaitable[Publish]]:
        async def prepare(item: Invocation) -> Publish:
            started = self.spans.start()
            outcome = "cancelled"
            try:
                driven = await self._drive(name, item)
                through = driven.through if isinstance(driven, _Reevaluated) else None
                result = driven.advance if isinstance(driven, _Reevaluated) else driven
                if isinstance(result, Advance):
                    outcome = (
                        "waiting"
                        if result.wait_seconds is not None or result.human is not None
                        else "completed"
                        if result.outcome is not None
                        else "advanced"
                    )
                    return terminal(name, self._commit(item, result, through))
                outcome = "closing"
                return terminal(name, result)
            except Exception as exc:
                outcome = error_outcome(exc)
                raise
            finally:
                row = item.run
                self.spans.record(
                    item.context,
                    name,
                    started,
                    task=row.task.id,
                    run=row.id,
                    iteration=item.iteration * 2 + int(row.waiting is not None)
                    if name == "RUN-15"
                    else item.iteration,
                    attempt=row.attempt,
                    outcome=outcome,
                    trace=row.trace_id,
                )

        return prepare

    def _commit(self, item: Invocation, result: Advance, through: int | None = None) -> Publish:
        row = item.run
        task = _task(row)

        async def publish(step: Step) -> Advance:
            if step.run != row or step.fence != item.lease.fence:
                raise StorageConflict("Mismatched stage generation.")
            if (
                result.delivery
                and await (await delivery_data(step.unit)).head(task) != result.delivery
            ):
                raise StorageConflict("A newer delivery exists.")
            if through is not None:
                # The re-evaluation commits with the closing of what it re-evaluated (229.31).
                await (await knowledge_data(step.unit)).settle(task, through)
            return result

        return publish

    async def _drive(self, name: str, item: Invocation) -> Advance | Publish | _Reevaluated:
        c = self.config
        ctx, row, run = item.context, item.run, item.lease.resource
        task = _task(row)
        iteration = item.iteration
        command_id: str | None = None
        previous: Ref | None = None
        report: SufficiencyReport | None = None
        adapter = (
            c.actions.planner if c.actions and name in ("RUN-12", "RUN-13", "RUN-14") else c.adapter
        )
        has_command = (
            c.actions is not None and name in ("RUN-14", "RUN-15", "RUN-18")
        ) or name in {"RUN-05", "RUN-08", "RUN-12", "RUN-13", "RUN-19"}
        async with self.access.open(
            ctx, "stage" if has_command else "query", run, write=has_command
        ) as (unit, permit):
            await require_lease(unit, item.lease)
            installed = await (await unit.repository(AdapterManifest)).get(c.manifest)
            source = await (await unit.repository(RequestEnvelope)).get(item.task.request)
            choice = select_mode(
                source.control_mode,
                c.minimum,
                (installed.control_modes,),
                current=item.task.effective_mode,
            )
            if choice.effective is None or choice.effective != item.task.effective_mode:
                raise PolicyDenied("This pipeline can no longer honor the active control mode.")
            if name == "RUN-12" and item.task.state == TaskState.WAITING_HUMAN:
                return close_clarification
            if name in ROUTED and await outstanding(unit, task):
                # A knowledge item this task used was stopped (229.31).
                back = reevaluation(item.task.state)
                if back is not None:
                    return back
            through = await (await knowledge_data(unit)).through(task) if name == "RUN-05" else None
            if has_command:
                state = await unit.security()
                # Replaying this stage must submit byte-identical command metadata.
                prior = await state.get("workflow-command", ctx.request_id)
                if prior is None:
                    command_id = self.access.ids.new("cmd")
                    await state.put(
                        "workflow-command", ctx.request_id, JsonObject({"id": command_id})
                    )
                    await self.access.record(unit, ctx, permit, (run, row.task))
                else:
                    command_id = str(prior.unpack()["id"])
            if name == "RUN-04":
                profile = await select_profile(
                    unit,
                    (
                        await (await unit.repository(TaskSpecification)).get(
                            item.task.specification
                        )
                    ).task_type,
                )
            if name in (
                "RUN-11",
                "RUN-12",
                "RUN-13",
                "RUN-14",
                "RUN-15",
                "RUN-16",
                "RUN-17",
                "RUN-18",
                "RUN-19",
                "RUN-20",
                "RUN-21",
            ):
                checkpoint = await _result(unit, row, "RUN-08", iteration)
                report = await (await unit.repository(SufficiencyReport)).get(
                    checkpoint.outputs[-1][0]
                )
                current = await latest_gate(unit, task, c.label)
                if (
                    not isinstance(current, PublishedGate)
                    or not current.current
                    or current.report != report
                ):
                    raise StorageConflict("The sufficiency report is no longer current.")
            prerequisite = {
                "RUN-13": "RUN-12",
                "RUN-14": "RUN-13",
                "RUN-18": "RUN-13",
                "RUN-19": "RUN-18" if c.actions else "RUN-13",
                "RUN-20": "RUN-19",
                "RUN-21": "RUN-19",
            }.get(name)
            if prerequisite:
                previous, prior_digest = (
                    await _result(unit, row, prerequisite, iteration)
                ).outputs[-1]

        def fields() -> dict[str, Any]:
            return dict(
                id=command_id,
                tenant=ctx.tenant,
                revision=1,
                created_at=item.task.created_at,
                created_by=ctx.principal,
                task=task,
                idempotency_key=ctx.request_id,
            )

        if name == "RUN-03":
            return Advance(TaskState.SCOPED)
        if name == "RUN-04":
            outputs = ((reference(profile), profile.digest),) if profile else ()
            return Advance(TaskState.ENRICHING, outputs=outputs)
        if name in ("RUN-05", "RUN-08"):
            request = EvaluateGate(**fields(), stage=c.label)
            if name == "RUN-05":
                assessment = await self.requirements.evaluate(ctx, request)
                evaluated = Advance(outputs=((reference(assessment), assessment.digest),))
                return evaluated if through is None else _Reevaluated(evaluated, through)
            outcome = await c.enrichment.run(
                ctx, request, round_limit=c.rounds, deadline=row.deadline, lease=item.lease
            )
            return Advance(
                outputs=(
                    (reference(outcome.run), outcome.run.digest),
                    (reference(outcome.report), outcome.report.digest),
                )
            )
        if report is None:
            raise InvalidValue("There is no stored gate assessment.")
        if name == "RUN-11":
            if report.decision == "awaiting_input":
                human = await self.clarifications.prepare(ctx, run, task, reference(report))
                return Advance(TaskState.WAITING_HUMAN, human=human)
            if report.decision in {"blocked", "not_evaluated"}:
                return Advance(
                    TaskState.BLOCKED,
                    reason="unassessed" if report.decision == "not_evaluated" else None,
                )
            return Advance(outputs=((reference(report), report.digest),))
        if name == "RUN-12":
            # The selection record precedes the package: later stages read the last output.
            built = await self.context.projection(
                ctx, ProjectContext(**fields(), stage=c.label, adapter=adapter)
            )
            result = built.result
            if isinstance(result, ContextBlock):
                return Advance(TaskState.BLOCKED, outputs=built.recorded)
            return Advance(outputs=(*built.recorded, (context_ref(result), result.digest)))
        if self.actions is not None and c.actions is not None:
            if name == "RUN-14":
                assert previous and command_id
                if item.task.effective_mode != ControlMode.EAIEF_CONTROLLED:
                    agent = c.actions.agent
                    if agent is None:
                        raise ConfigurationError("Provide an agent proposal for this control mode.")
                    proposal = await agent(ctx, task, previous)
                    return await self.actions.propose(item, proposal.model_dump_json(), command_id)
                reply = await c.calls.complete_context(
                    ctx,
                    CallBudget(task, c.label, c.bounds, row.deadline),
                    c.model,
                    c.actions.planner,
                    previous,
                )
                observation = reply[-1].observation
                if observation is None or not reply[-1].final:
                    raise InvalidValue("Missing planning observation.")
                async with self.access.open(ctx, "query", run, write=False) as (unit, _):
                    recorded = await (await unit.repository(ModelObservation)).get(observation)
                if recorded.output is None or recorded.output != reply[-1].text:
                    raise InvalidValue("Missing recorded plan.")
                proposed = await self.actions.propose(item, recorded.output, command_id, previous)
                return replace(
                    proposed, outputs=((observation, recorded.digest), *proposed.outputs)
                )
            if name in ("RUN-15", "RUN-16", "RUN-17", "RUN-18"):
                async with self.access.open(ctx, "query", run, write=False) as (unit, _):
                    plan_stage = await _result(unit, row, "RUN-14", iteration)
                    action = await proposed_action(unit, plan_stage, task)
                    # RUN-14 checked the package of its model call; the admission, the dispatch
                    # and the final answer check the same package again (249.4, 261.4 a).
                    basis = None
                    if plan_stage.outputs[1][0].kind == "model_observation":
                        basis = (await _result(unit, row, "RUN-13", iteration)).outputs[-1][0]
                    if name in ("RUN-16", "RUN-17"):
                        admission = await _result(unit, row, "RUN-15", 2 * iteration)
                    if name == "RUN-17":
                        dispatch = await _result(unit, row, DISPATCH_STAGE, iteration)
                        reevaluate = await outstanding(unit, task)
                if name == "RUN-15":
                    assert command_id
                    if row.waiting:
                        return await self.actions.after_ballot(item, action, basis)
                    return await self.actions.prepare(
                        item, action, installed, source.control_mode, command_id, basis
                    )
                if name == "RUN-16":
                    return await self.actions.execute(item, action, admission, basis)
                if name == "RUN-17":
                    return await self.actions.disposition(item, action, dispatch, reevaluate)
                # The action ran and stays verified. No result is composed on an erased basis,
                # even when what is left would still pass the gate.
                if refused := await self.actions.admissible(item, action, basis):
                    return refused
                built = await self.context.projection(
                    ctx, ProjectContext(**fields(), stage=c.label, adapter=c.adapter)
                )
                package = built.result
                if isinstance(package, ContextBlock):
                    return Advance(TaskState.BLOCKED, outputs=built.recorded)
                answer = await c.calls.complete_context(
                    ctx,
                    CallBudget(task, c.label, c.bounds, row.deadline),
                    c.model,
                    c.adapter,
                    context_ref(package),
                )
                observation = answer[-1].observation
                if observation is None or not answer[-1].final:
                    raise InvalidValue("Missing final answer.")
                async with self.access.open(ctx, "query", run, write=False) as (unit, _):
                    recorded = await (await unit.repository(ModelObservation)).get(observation)
                return Advance(
                    outputs=(
                        *built.recorded,
                        (context_ref(package), package.digest),
                        (observation, recorded.digest),
                    )
                )

        if previous is None:
            raise StorageConflict("This stage has no predecessor.")
        if name == "RUN-13":
            view = await self.context.reopen(ctx, task, previous)
            rebuilt: tuple[tuple[Ref, str], ...] = ()
            if view.invalidated:
                child = replace(ctx, request_id=digest([ctx.request_id, "reproject"]))
                built = await self.context.projection(
                    child, ProjectContext(**fields(), stage=c.label, adapter=adapter)
                )
                refreshed = built.result
                if isinstance(refreshed, ContextBlock):
                    return Advance(TaskState.BLOCKED, outputs=built.recorded)
                previous = context_ref(refreshed)
                prior_digest = refreshed.digest
                rebuilt = (*built.recorded, (previous, prior_digest))
                view = await self.context.reopen(ctx, task, previous)
            if view.invalidated or view.verification != "verified":
                return Advance(TaskState.BLOCKED, outputs=rebuilt)
            if c.actions:
                return Advance(TaskState.PLANNING, outputs=rebuilt or ((previous, prior_digest),))
            answer = await c.calls.complete_context(
                ctx, CallBudget(task, c.label, c.bounds, row.deadline), c.model, c.adapter, previous
            )
            observation = answer[-1].observation
            if observation is None or not answer[-1].final:
                raise InvalidValue("Missing final model observation.")
            async with self.access.open(ctx, "query", run, write=False) as (unit, _):
                recorded = await (await unit.repository(ModelObservation)).get(observation)
            return Advance(TaskState.PLANNING, outputs=(*rebuilt, (observation, recorded.digest)))
        if name == "RUN-18":
            return Advance(TaskState.VALIDATING)
        if name == "RUN-19":
            ref = await self.gate.release(
                ctx, ReleaseResult(**fields(), result=previous, validations=())
            )
            async with self.access.open(ctx, "query", run, write=False) as (unit, _):
                delivery = await (await delivery_data(unit)).get(ref)
            return Advance(outputs=((ref, delivery.digest),))
        if name == "RUN-21" and row.waiting:
            return close_review
        delivered = await self.gate.reader.read(ctx, task, previous)
        if name == "RUN-20":
            if delivered.disposition == "escalated":
                async with self.access.open(ctx, "query", run, write=False) as (unit, _):
                    target = await (await delivery_data(unit)).get(previous)
                step = await self.reviews.prepare(
                    c.reviewer, run, task, previous, target.digest, c.review_seconds
                )
                return Advance(human=step)
            return Advance()
        if name == "RUN-21":
            return replace(self.final(report.decision, delivered.disposition), delivery=previous)
        raise InvalidValue("Unknown analysis stage.")

    async def create(
        self,
        ctx: RequestContext,
        command: CreateTask,
        prompt: OriginalPrompt,
        request: RequestEnvelope,
        specification: TaskSpecification | None = None,
        *,
        budget: CallBudget | None = None,
    ) -> Operation:
        if self._closed:
            raise ConfigurationError("The engine has closed.")
        if self.config.manifest.tenant != ctx.tenant:
            raise MissingRecord("Task configuration unavailable.")
        started = self.spans.start()
        try:
            binding = await self.intake.begin(ctx, command, prompt, request, specification)
            if binding.fresh:
                # Intake executes and checkpoints RUN-01 and RUN-02 in its committed write.
                for name in ("RUN-01", "RUN-02"):
                    self.spans.record(
                        ctx,
                        name,
                        started,
                        task=binding.task.id,
                        run=binding.run.id,
                        iteration=0,
                        attempt=1,
                        outcome="advanced",
                        trace=ctx.trace_id,
                    )
            return await self.intake.finish(ctx, binding, spec=specification, budget=budget)
        finally:
            await self.spans.flush()

    async def read(self, ctx: RequestContext, task: Ref) -> TaskView:
        if task.kind != "task" or task.tenant != ctx.tenant:
            raise MissingRecord("Task unavailable.")
        async with self.access.open(ctx, "read", task, write=False) as (unit, _):
            record = await (await unit.idempotency("workflow.task")).lookup(task.id)
            if record is None:
                raise MissingRecord("Task unavailable.")
            current = await (await unit.repository(WorkflowRun)).get(
                await (await workflow_data(unit)).head(record.result)
            )
            if current.principal != ctx.principal or current.task.id != task.id:
                raise MissingRecord("Task unavailable.")
            active = await (await unit.repository(Task)).get(current.task)
            operation = await (await unit.repository(Operation)).get(current.operation)
            # The view's operation names this task and its run: run and cancel act on that run.
            named = operation.task
            if (
                named is None
                or replace(named, revision=1) != _task(current)
                or operation.run != record.result
            ):
                raise StorageConflict("The task operation belongs to another run.")
            modes: list[ModeDecision] = []
            key = active.mode_decision
            while key:
                mode = await (await unit.repository(ModeDecision)).get(key)
                if mode.task.id != task.id or mode in modes:
                    raise StorageConflict("Invalid control history.")
                modes.append(mode)
                key = mode.previous
            gate = await latest_gate(unit, _task(current), self.config.label)
            gaps = gate.report.gaps if isinstance(gate, PublishedGate) and gate.current else ()
            pending = None
            if (
                current.pipeline_digest != self.workflow.pipeline
                and operation.status == "running"
                and active.state
                in (
                    TaskState.EXECUTING,
                    TaskState.CANCEL_REQUESTED,
                    TaskState.RECONCILING,
                    TaskState.VALIDATING,
                )
            ):
                foreign = await disposition(unit, current, active)
                if foreign is not None:
                    pending = foreign.pending
            elif (
                self.actions
                and operation.status == "running"
                and active.state in (TaskState.RECONCILING, TaskState.VALIDATING)
                and self.stages[current.cursor] == "RUN-17"
            ):
                reopened = await (await unit.security()).get("workflow-reopened", current.id)
                epoch = int(str(reopened.unpack()["revision"])) if reopened else 0
                iteration = active.specification.revision - 1 + epoch
                dispatch = await _result(unit, current, DISPATCH_STAGE, iteration)
                proposal = await _result(unit, current, "RUN-14", iteration)
                request = await proposed_action(unit, proposal, _task(current))
                status = await dispatch_status(unit, dispatch, DISPATCH_STAGE, request)
                pending = status.pending if status else None
            return TaskView(active, operation, current.waiting, tuple(modes), gaps, pending)

    async def run(self, ctx: RequestContext, command: RunTask | ResumeTask) -> Operation:
        async with self._work():
            return await self._run(ctx, command)

    async def _run(self, ctx: RequestContext, command: RunTask | ResumeTask) -> Operation:
        if command.created_by != ctx.principal or command.tenant != ctx.tenant:
            raise PolicyDenied()
        view = await self.read(ctx, command.task)
        run = view.operation.run
        if run is None:
            raise StorageConflict("The task has no workflow.")
        if isinstance(command, ResumeTask):
            for service in self.access.coordinators:
                if service.tenant == ctx.tenant:
                    await self._sweep(service, self._limit)
            if view.task.state == TaskState.BLOCKED:
                if not await self.workflow.reopen(ctx, run, command):
                    return view.operation
                view = await self.read(ctx, command.task)
        op = view.operation
        if (
            self.actions
            and view.task.state == TaskState.AWAITING_APPROVAL
            and view.waiting
            and isinstance(command, ResumeTask)
        ):
            if not await self.actions.wake(ctx, run, view.waiting):
                return op
        if (
            op.status in {"completed", "failed", "cancelled"}
            or view.task.state == TaskState.BLOCKED
            or (view.waiting is not None and not isinstance(command, ResumeTask))
        ):
            return op
        for _ in self.stages:
            lease = await self.workflow.acquire(run, self.access.ids.new("req"))
            op, suspended = await self.workflow.advance(ctx, run, lease)
            if suspended or op.status != "running":
                return op
        return op

    async def resume(self, ctx: RequestContext, command: ResumeTask) -> Operation:
        return await self.run(ctx, command)

    async def clarify(self, ctx: RequestContext, command: ClarifyTask) -> TaskSpecification:
        return await self.clarifications.answer(ctx, command)

    async def decide_review(self, ctx: RequestContext, command: DecideReview) -> ReviewDecision:
        return await self.reviews.decide(ctx, command)

    async def cancel(self, ctx: RequestContext, command: CancelTask) -> Operation:
        if command.created_by != ctx.principal or command.tenant != ctx.tenant:
            raise PolicyDenied()
        run = (await self.read(ctx, command.task)).operation.run
        if run is None:
            raise StorageConflict("The task has no workflow.")
        return await self.workflow.cancel(
            replace(ctx, request_id=digest(["cancel", command.idempotency_key])),
            run,
            command.reason,
        )

    async def delivered(self, ctx: RequestContext, task: Ref) -> DeliveryView:
        view = await self.read(ctx, task)
        if view.task.delivery is None:
            raise MissingRecord("Delivery unavailable.")
        return await self.gate.reader.read(
            ctx, Ref("task", task.id, 1, ctx.tenant), view.task.delivery
        )


class Operations:
    def __init__(self, access: WorkflowAccess) -> None:
        self.access = access

    async def read(self, ctx: RequestContext, target: Ref) -> Operation:
        if target.kind != "operation" or target.tenant != ctx.tenant:
            raise MissingRecord("Operation unavailable.")
        async with self.access.open(ctx, "query", target, write=False) as (unit, _):
            repo = await unit.repository(Operation)
            try:
                op = await repo.get(target)
            except MissingRecord:
                raise MissingRecord("Operation unavailable.") from None
            if op.run is None:
                raise MissingRecord("Operation unavailable.")
            current = await (await unit.repository(WorkflowRun)).get(
                await (await workflow_data(unit)).head(op.run)
            )
            if current.principal != ctx.principal or current.operation.id != target.id:
                raise MissingRecord("Operation unavailable.")
            return await repo.get(current.operation)
