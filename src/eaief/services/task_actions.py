"""Coordinate an admitted action with the task. The approval service owns the ballot."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal

from eaief.kernel.canonical import digest
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    ActionIntent,
    AdapterManifest,
    ApprovalBinding,
    ApprovalRequest,
    Execution,
    HumanStep,
    IdempotencyEntry,
    JsonObject,
    ModeDecision,
    Plan,
    PlanStep,
    PolicyDecision,
    ProposePlan,
    RequestApproval,
    RequestExecution,
    StageCheckpoint,
    Task,
    TaskState,
    ValidatePlan,
    Validation,
    WorkflowRun,
)
from eaief.model.base import Digest, Value
from eaief.model.policy import reference as permit_ref
from eaief.model.state_machines import ApprovalState, ExecutionState
from eaief.ports.action_storage import action_data
from eaief.ports.context_storage import context_data
from eaief.ports.storage import SecurityUnit, require_lease
from eaief.ports.workflow import Advance, Invocation
from eaief.ports.workflow_storage import dispatch_status, workflow_data
from eaief.services.approvals import ApprovalRequests
from eaief.services.approvals.decisions import request_head
from eaief.services.capabilities.requests import verdict
from eaief.services.execution import Assessment, ExecutionBroker
from eaief.services.execution.effects import Effect, standing_effects
from eaief.services.execution.journal import execution_ref
from eaief.services.planning import action_digest
from eaief.services.planning.service import current_plan
from eaief.services.policy.risk import RISK
from eaief.services.requirements.store import reference
from eaief.services.task_intake import select_mode
from eaief.services.task_knowledge import require_current
from eaief.services.workflow import WorkflowAccess

DISPATCH_STAGE = "RUN-16"

Directive = Literal["block", "replan"]


class Proposal(Value):
    """One untrusted action. Identities, risk floors and plan lineage come from the host."""

    step: PlanStep
    target: Ref
    parameters: JsonObject
    expected_effect: Digest


@dataclass(frozen=True)
class ActionSettings:
    """Risk floors and failure outcomes are required even for a normally unconditional action."""

    broker: ExecutionBroker
    planner: Ref
    profile: Ref
    classification: str
    scope: str
    minimums: Mapping[str, ControlMode]
    approval_failure: Directive
    approval_expiry: Directive
    replans: int
    agent: Callable[[RequestContext, Ref, Ref], Awaitable[Proposal]] | None = None

    def __post_init__(self) -> None:
        if (
            not self.classification.strip()
            or not self.scope.strip()
            or self.planner.tenant != self.profile.tenant
            or set(self.minimums) != set(RISK)
            or any(not isinstance(m, ControlMode) for m in self.minimums.values())
            or type(self.replans) is not int
            or self.replans < 0
            or any(
                d not in ("block", "replan") or (d == "replan" and not self.replans)
                for d in (self.approval_expiry, self.approval_failure)
            )
        ):
            raise ConfigurationError("Specify the risk minimums and bounded approval outcomes.")


def request_ref(request: ApprovalRequest) -> Ref:
    return Ref("approval_request", request.id, request.revision, request.tenant)


async def _check_ballot_receipt(unit: SecurityUnit, question: HumanStep) -> None:
    """A wake records a real ballot result, never authority to ignore a later change."""
    receipt = await (await unit.idempotency("workflow.approval")).lookup(question.id)
    if receipt is None:
        return
    current = await request_head(unit, question.target)
    recorded = current
    # An approval can be withdrawn, expire or be consumed after the signal.
    if current.state in (
        ApprovalState.REVOKED,
        ApprovalState.EXPIRED,
        ApprovalState.CONSUMED,
    ) and receipt.result != request_ref(current):
        try:
            recorded = await (await unit.repository(ApprovalRequest)).get(receipt.result)
        except MissingRecord as exc:
            raise StorageConflict("Missing approval receipt evidence.") from exc
        if (
            recorded.id != current.id
            or recorded.revision >= current.revision
            or recorded.state != ApprovalState.APPROVED
        ):
            raise StorageConflict("Invalid historical approval receipt.")
    if receipt.result != request_ref(recorded) or receipt.fingerprint != recorded.digest:
        raise StorageConflict("Inconsistent approval receipt.")


def check_binding(assessment: Assessment, request: ApprovalRequest) -> None:
    if (
        request.requester != assessment.intent.created_by
        or request.binding.plan != assessment.intent.plan
        or request.binding.intent_digest != action_digest(assessment.intent)
    ):
        raise StorageConflict("The ballot belongs to another action.")


class ErasedBasis(MissingRecord):
    """The package of the planning call has an erased item, so its text is not stored (#63)."""


async def unerased(unit: SecurityUnit, package: Ref | None) -> None:
    if package is not None and await (await context_data(unit)).erased(package):
        raise ErasedBasis("The package contains erased evidence.")


class ActionRan(StorageConflict):
    """An earlier action of the task still has its effect, or its effect is not settled (#114)."""


def repeats(earlier: tuple[Effect, ...], *, approved: bool) -> ActionRan | None:
    """Why the task admits no further action, or None (262.2).

    An unsettled execution holds back every action. A settled effect in place holds back an action
    that nobody approved: its approval, if it had one, does not carry over to this intent.
    """
    held = next((e for e in earlier if not e.settled), None)
    if held is not None:
        return ActionRan(f"An earlier action of this task is not settled: {held.name}.")
    if earlier and not approved:
        return ActionRan(f"An action of this task has already run: {earlier[-1].name}.")
    return None


class ActionSteps:
    def __init__(self, access: WorkflowAccess, settings: ActionSettings) -> None:
        self.access = access
        self.config = settings
        self.broker = settings.broker
        if access.store is not self.broker.policy.store:
            raise ConfigurationError("The broker must use the task store.")

    async def propose(
        self, item: Invocation, model_text: str, command_id: str, package: Ref | None = None
    ) -> Advance:
        """Only service validation can turn a proposed step into a plan head.

        ``package`` is the package of the model call that wrote ``model_text``. The plan write and
        the request write each check, inside their transaction, that no item of it is erased, so
        an erasure committed before either write is seen and the stage blocks (245.4.4, #63). The
        first transaction keeps only the digest of the text.
        """
        try:
            return await self._propose(item, model_text, command_id, package)
        except ErasedBasis:
            return Advance(TaskState.BLOCKED)

    async def _refused(
        self, item: Invocation, command: RequestExecution, repeat: ActionRan | None = None
    ) -> tuple[Ref, str]:
        """Store the refusal as a failed verdict on the plan, once per attempt.

        The reason is the erased basis unless ``repeat`` names an earlier action of the task.
        """
        ctx, run = item.context, item.lease.resource
        key = digest([ctx.request_id, "erased-basis" if repeat is None else "action-ran"])
        async with self.access.open(ctx, "stage", run, write=True) as (unit, permit):
            await require_lease(unit, item.lease)
            bindings = await unit.idempotency("workflow.refused")
            prior = await bindings.lookup(key)
            if prior is not None:
                return prior.result, prior.fingerprint
            error = repeat or ErasedBasis("The package contains erased evidence.")
            target = await verdict(self.broker.policy, unit, ctx, command.intent.plan, error)
            row = await (await unit.repository(Validation)).get(target)
            await bindings.bind(IdempotencyEntry(key=key, fingerprint=row.digest, result=target))
            await self.access.record(unit, ctx, permit, (run, target))
        return target, row.digest

    async def admissible(
        self, item: Invocation, command: RequestExecution, package: Ref | None
    ) -> Advance | None:
        """None, or the block that RUN-15 and RUN-18 store for an erased item (249.4, 261.4 a)."""
        if package is None:
            return None
        run = item.lease.resource
        async with self.access.open(item.context, "query", run, write=False) as (unit, _):
            try:
                await unerased(unit, package)
            except ErasedBasis:
                pass
            else:
                return None
        return Advance(TaskState.BLOCKED, outputs=(await self._refused(item, command),))

    async def _earlier(self, item: Invocation, command: RequestExecution) -> tuple[Effect, ...]:
        """The effects that earlier actions of the task left in place or unsettled."""
        run = item.lease.resource
        async with self.access.open(item.context, "query", run, write=False) as (unit, _):
            return await standing_effects(unit, command.intent.task, command.idempotency_key)

    async def _propose(
        self, item: Invocation, model_text: str, command_id: str, package: Ref | None
    ) -> Advance:
        ctx, run = item.context, item.lease.resource
        task = Ref("task", item.task.id, 1, ctx.tenant)
        draft = Proposal.model_validate_json(model_text)
        async with self.access.open(ctx, "stage", run, write=True) as (unit, permit):
            await require_lease(unit, item.lease)
            if await (await workflow_data(unit)).head(run) != reference(item.run):
                raise StorageConflict("The workflow changed during planning.")
            data = await action_data(unit)
            state = await unit.security()
            record = await state.get("workflow-plan", ctx.request_id)
            if record is None:
                prior = await data.latest("plan", task.id)
                record = JsonObject(
                    {
                        "plan": prior.target.id if prior else self.access.ids.new("pln"),
                        "revision": prior.sequence + 1 if prior else 1,
                        "validate": self.access.ids.new("cmd"),
                        "request": self.access.ids.new("cmd"),
                        "intent": self.access.ids.new("act"),
                        "digest": digest(model_text),
                    }
                )
                await state.put("workflow-plan", ctx.request_id, record)
                await self.access.record(unit, ctx, permit, (run, task))
            stored = record.unpack()
            if stored["digest"] != digest(model_text):
                raise StorageConflict("A different plan was proposed for this attempt.")
        revision = int(str(stored["revision"]))
        if revision > self.config.replans + 1:
            return Advance(TaskState.BLOCKED)
        plan_id = str(stored["plan"])
        previous = Ref("plan", plan_id, revision - 1, ctx.tenant) if revision > 1 else None
        common: dict[str, Any] = dict(
            tenant=ctx.tenant, created_by=ctx.principal, created_at=item.task.created_at
        )
        plan = Plan(
            **common,
            id=plan_id,
            revision=revision,
            task=task,
            steps=(draft.step,),
            previous=previous,
        )
        service = self.broker.admission.planning
        plan_ref = await service.propose(
            ctx,
            ProposePlan(
                **common, id=command_id, revision=1, plan=plan, idempotency_key=ctx.request_id
            ),
            guard=lambda unit: unerased(unit, package),
        )
        validation_id = digest([ctx.request_id, "validation"])
        validation = await service.validate(
            replace(ctx, request_id=validation_id),
            ValidatePlan(
                **common,
                id=str(stored["validate"]),
                revision=1,
                plan=plan_ref,
                profile=self.config.profile,
                idempotency_key=validation_id,
            ),
        )
        key = digest([ctx.request_id, plan.digest, draft.step.key])
        intent = ActionIntent(
            **common,
            id=str(stored["intent"]),
            revision=1,
            task=task,
            plan=plan_ref,
            step=draft.step.key,
            capability=draft.step.capability,
            target=draft.target,
            parameters=draft.parameters,
            expected_effect=draft.expected_effect,
            data_classification=self.config.classification,
            scope=self.config.scope,
            idempotency_key=key,
        )
        request = RequestExecution(
            **common, id=str(stored["request"]), revision=1, intent=intent, idempotency_key=key
        )
        async with self.access.open(ctx, "stage", run, write=True) as (unit, permit):
            await require_lease(unit, item.lease)
            await unerased(unit, package)
            result = await (await unit.repository(Validation)).get(validation)
            if result.target != plan_ref or result.outcome != "passed":
                raise InvalidValue("The proposed action plan was not validated.")
            binding = await unit.idempotency("workflow.action")
            prior_request = await binding.lookup(key)
            if prior_request is None:
                await (await unit.repository(RequestExecution)).append(request, 0)
                await binding.bind(
                    IdempotencyEntry(key=key, fingerprint=request.digest, result=reference(request))
                )
                await self.access.record(unit, ctx, permit, (run, reference(request), validation))
            elif prior_request.fingerprint != request.digest or prior_request.result != reference(
                request
            ):
                raise StorageConflict("A different action belongs to the plan.")
        return Advance(
            outputs=(
                (plan_ref, plan.digest),
                (validation, result.digest),
                (reference(request), request.digest),
            )
        )

    async def prepare(
        self,
        item: Invocation,
        command: RequestExecution,
        manifest: AdapterManifest,
        requested: ControlMode,
        request_id: str,
        package: Ref | None = None,
    ) -> Advance:
        """RUN-15. Never queue while preparing a question or refusing a risk floor.

        ``package`` is the package of the planning call. An erased item in it blocks the stage
        before an approval is asked for or a permit admitted (249.4). So does an earlier action of
        the task whose effect is in place, unless this one needs an approval of its own (262.2).
        """
        ctx, task, run = item.context, item.task, item.lease.resource
        target = Ref("task", task.id, 1, task.tenant)
        if (
            command.intent.task != target
            or task.run != run
            or task.state != TaskState.PLANNING
            or command.created_by != ctx.principal
            or item.run.principal != ctx.principal
            or task.effective_mode is None
            or task.mode_decision is None
        ):
            raise InvalidValue("Expected a planned action belonging to the requester.")
        refused = await self.admissible(item, command, package)
        if refused is not None:
            return refused
        assessed = await self.broker.assess(ctx, command)
        if isinstance(assessed, Execution):
            raise StorageConflict("An execution already exists for this plan.")
        floor = self.config.minimums[assessed.risk]
        choice = select_mode(
            requested, floor, (manifest.control_modes,), current=task.effective_mode
        )
        now = self.access.clock.now()
        mode = ModeDecision(
            id=self.access.ids.new("deg"),
            tenant=ctx.tenant,
            revision=1,
            created_at=now,
            created_by=ctx.principal,
            task=target,
            requested=requested,
            minimum=floor,
            declared=choice.declared,
            effective=choice.effective,
            stage="RUN-15",
            reason=choice.reason,
            manifest=Ref("adapter", manifest.id, manifest.revision, manifest.tenant),
            previous=task.mode_decision,
        )
        evidence: tuple[tuple[Ref, str], ...] = (
            (assessed.target, assessed.intent.digest),
            (permit_ref(assessed.decision), assessed.decision.digest),
        )
        if choice.effective != task.effective_mode:
            return Advance(TaskState.BLOCKED, outputs=evidence, mode=mode)
        permitted = assessed.decision.effect == "permit"
        earlier = await self._earlier(item, command)
        repeat = repeats(earlier, approved=not permitted)
        if repeat is not None:
            refusal = await self._refused(item, command, repeat)
            return Advance(TaskState.BLOCKED, outputs=(*evidence, refusal), mode=mode)
        evidence = (*evidence, *(e.evidence for e in earlier))
        if permitted:
            return Advance(TaskState.EXECUTING, outputs=evidence, mode=mode)
        request = await self._request(item, assessed, request_id)
        check_binding(assessed, request)
        if request.state != ApprovalState.PENDING:
            raise StorageConflict("Expected the initial approval request.")
        step = HumanStep(
            id=self.access.ids.new("hst"),
            tenant=ctx.tenant,
            revision=1,
            created_by=ctx.principal,
            created_at=now,
            task=target,
            run=run,
            stage="RUN-15",
            kind="approval",
            target=request_ref(request),
            asked_digest=request.digest,
            eligibility=request.binding.policy_decision,
            expires_at=min(request.expires_at, item.run.deadline),
            on_expiry=self.config.approval_expiry,
            state="open",
        )
        return Advance(
            TaskState.AWAITING_APPROVAL,
            outputs=(*evidence, (step.target, request.digest)),
            mode=mode,
            human=step,
        )

    async def _request(
        self, item: Invocation, assessed: Assessment, command_id: str
    ) -> ApprovalRequest:
        ctx, run = item.context, item.lease.resource
        # Preserve the first decision's identity across a crash before the checkpoint.
        # The approval service rechecks its currency even on a replay.
        key = digest([ctx.request_id, assessed.target.id])
        async with self.access.open(ctx, "stage", run, write=True) as (unit, permit):
            await require_lease(unit, item.lease)
            bindings = await unit.idempotency("workflow.ballot")
            original = await bindings.lookup(key)
            if original is None:
                original = IdempotencyEntry(
                    key=key,
                    fingerprint=assessed.intent.digest,
                    result=permit_ref(assessed.decision),
                )
                await bindings.bind(original)
                await self.access.record(unit, ctx, permit, (run, original.result))
            if original.fingerprint != assessed.intent.digest:
                raise StorageConflict("The admitted action changed.")
        command = RequestApproval(
            id=command_id,
            tenant=ctx.tenant,
            revision=1,
            created_by=ctx.principal,
            created_at=item.task.created_at,
            idempotency_key=key,
            binding=ApprovalBinding(
                intent_digest=action_digest(assessed.intent),
                plan=assessed.intent.plan,
                policy_decision=original.result,
            ),
            reason="Review the proposed action.",
        )
        service = ApprovalRequests(self.broker.policy)
        target = await service.request(ctx, command, assessed.target)
        return await service.read(ctx, target)

    async def wake(self, ctx: RequestContext, run: Ref, waiting: Ref) -> bool:
        """Use the approval service's latest result. Never accept an outcome supplied by a caller."""
        async with self.access.open(ctx, "query", run, write=False) as (unit, _):
            question = await (await unit.repository(HumanStep)).get(waiting)
            if (
                question.run != run
                or question.kind != "approval"
                or question.created_by != ctx.principal
            ):
                raise PolicyDenied()
            await _check_ballot_receipt(unit, question)
        result = await self.broker.approvals.current_request(ctx, question.target)
        if result.state == ApprovalState.PENDING:
            return False
        if result.state == ApprovalState.EXPIRED:
            return True
        async with self.access.open(ctx, "signal", run, write=True) as (unit, permit):
            data = await workflow_data(unit)
            position = await (await unit.repository(WorkflowRun)).get(await data.head(run))
            if (
                position.waiting != waiting
                or position.principal != ctx.principal
                or await request_head(unit, question.target) != result
            ):
                raise StorageConflict("The pending ballot changed.")
            answers = await unit.idempotency("workflow.approval")
            if await answers.lookup(waiting.id) is None:
                await answers.bind(
                    IdempotencyEntry(
                        key=waiting.id, fingerprint=result.digest, result=request_ref(result)
                    )
                )
                await self.access.record(unit, ctx, permit, (run, waiting, request_ref(result)))
                await data.leased_until(run, self.access.clock.now())
        return True

    async def after_ballot(
        self, item: Invocation, command: RequestExecution, package: Ref | None = None
    ) -> Advance:
        """An expired or refused ballot can only block or restart from a fresh requirements check.

        An approval is not admitted into execution once an item of ``package`` is erased (249.4).
        """
        ctx, run = item.context, item.lease.resource
        if not item.run.waiting or item.task.state != TaskState.AWAITING_APPROVAL:
            raise InvalidValue("Expected a pending approval.")
        async with self.access.open(ctx, "query", run, write=False) as (unit, _):
            question = await (await unit.repository(HumanStep)).get(item.run.waiting)
            original = await (await unit.repository(ApprovalRequest)).get(question.target)
            if (
                question.run != run
                or question.kind != "approval"
                or question.state != "open"
                or question.task != command.intent.task
                or question.asked_digest != original.digest
                or original.binding.intent_digest != action_digest(command.intent)
                or original.binding.plan != command.intent.plan
                or original.requester != ctx.principal
            ):
                raise StorageConflict("The approval does not match this task.")
            await _check_ballot_receipt(unit, question)
        result = await self.broker.approvals.current_request(ctx, question.target)
        if result.state == ApprovalState.PENDING:
            raise StorageConflict("The ballot is still open.")
        outputs: tuple[tuple[Ref, str], ...] = ((request_ref(result), result.digest),)
        if result.state == ApprovalState.APPROVED:
            refused = await self.admissible(item, command, package)
            if refused is not None:
                return refused
            earlier = await self._earlier(item, command)
            repeat = repeats(earlier, approved=True)
            if repeat is not None:
                refusal_ref = await self._refused(item, command, repeat)
                return Advance(TaskState.BLOCKED, outputs=(*outputs, refusal_ref))
            outputs = (*outputs, *(e.evidence for e in earlier))
            return Advance(TaskState.EXECUTING, outputs=outputs)
        directive = (
            self.config.approval_expiry
            if result.state == ApprovalState.EXPIRED
            else self.config.approval_failure
        )
        if directive == "replan" and command.intent.plan.revision <= self.config.replans:
            return Advance(TaskState.ENRICHING, outputs=outputs, replan=True)
        return Advance(TaskState.BLOCKED, outputs=outputs)

    async def execute(
        self,
        item: Invocation,
        command: RequestExecution,
        admission: StageCheckpoint,
        package: Ref | None = None,
    ) -> Advance:
        """Check the fence and ballot at queue creation and immediately before broker entry.

        The queue transaction also checks that no item of ``package`` is erased. The check and the
        execution write share one write transaction, so an erasure commits before it and is seen,
        or waits until the execution is stored (249.4). The same transaction checks again that no
        earlier action of the task stands in the way (262.2). A refusal is stored as a failed verdict;
        the task cannot leave ``executing`` for ``blocked`` here, so RUN-17 blocks it.
        """
        ctx, run = item.context, item.lease.resource
        if item.task.state not in (TaskState.EXECUTING, TaskState.CANCEL_REQUESTED):
            raise StorageConflict("The task is not executing.")
        submitted = next(
            (address for address, _ in admission.outputs if address.kind == "policy_decision"), None
        )
        ballot = next(
            (address for address, _ in admission.outputs if address.kind == "approval_request"),
            None,
        )
        if submitted is None or admission.run != run:
            raise InvalidValue("Missing action assessment.")

        async def check(unit: SecurityUnit, decision: PolicyDecision) -> None:
            await require_lease(unit, item.lease)
            await require_current(unit, command.intent.task)
            if await (await workflow_data(unit)).head(run) != reference(item.run):
                raise StorageConflict("The task moved before queueing.")
            assessed = await (await unit.repository(PolicyDecision)).get(submitted)
            if (
                assessed.principal != ctx.principal
                or assessed.resource != decision.resource
                or assessed.policy_epoch != decision.policy_epoch
                or assessed.effect != decision.effect
                or assessed.obligations != decision.obligations
                or assessed.rules != decision.rules
            ):
                raise StorageConflict("The submission decision changed.")
            await current_plan(unit, command.intent.plan)
            earlier = await standing_effects(unit, command.intent.task, command.idempotency_key)
            repeat = repeats(earlier, approved=ballot is not None)
            if repeat is not None:
                raise repeat
            if ballot is None:
                if assessed.effect != "permit":
                    raise StorageConflict("The action requires approval.")
                return
            current = await request_head(unit, ballot)
            if (
                current.state != ApprovalState.APPROVED
                or current.expires_at <= self.access.clock.now()
                or current.requester != ctx.principal
                or current.binding.plan != command.intent.plan
                or current.binding.intent_digest != action_digest(command.intent)
                or current.binding.policy_decision != submitted
            ):
                raise StorageConflict("Approval is no longer current.")

        # A refusal raised by the queue callback is returned unchanged after
        # the broker has recorded it. Other conflicts (including an uncertain
        # withdrawal) must leave this stage available for recovery.
        refusal: StorageConflict | None = None
        erased = False

        async def fenced(unit: SecurityUnit, decision: PolicyDecision) -> None:
            nonlocal refusal, erased
            try:
                try:
                    await unerased(unit, package)
                except ErasedBasis as error:
                    erased = True
                    raise StorageConflict(str(error)) from error
                await check(unit, decision)
            except StorageConflict as error:
                refusal = error
                raise

        async def verdicts() -> None:
            if erased:
                await self._refused(item, command)
            elif isinstance(refusal, ActionRan):
                await self._refused(item, command, refusal)

        try:
            row = await self.broker.request(ctx, command, ballot, check=fenced)
        except StorageConflict as error:
            if error is not refusal:
                raise
            await verdicts()
            return Advance(TaskState.VALIDATING, outputs=((reference(command), command.digest),))
        # The erasure or the change of an earlier action committed after the queue write; the
        # broker withdrew the queued execution before submission.
        await verdicts()
        target = execution_ref(row)
        if row.state == ExecutionState.QUEUED:
            raise StorageConflict("The queued action still requires the broker.")
        state = (
            TaskState.VALIDATING if row.state == ExecutionState.VERIFIED else TaskState.RECONCILING
        )
        return Advance(state, outputs=((target, row.digest),))

    async def disposition(
        self,
        item: Invocation,
        command: RequestExecution,
        dispatch: StageCheckpoint,
        reevaluate: bool = False,
    ) -> Advance:
        """Settle the dispatch. A submission refused for a pending knowledge notice, and never
        queued, returns the task to RUN-05 unless its cancellation was requested (229.31)."""
        ctx = item.context
        if dispatch.run != item.lease.resource:
            raise StorageConflict("Missing execution record.")
        async with self.access.open(ctx, "query", dispatch.run, write=False) as (unit, _):
            status = await dispatch_status(unit, dispatch, DISPATCH_STAGE, command)
            before = await (await unit.repository(Task)).get(dispatch.inputs[0][0])
        if status is None:
            if item.task.state != TaskState.VALIDATING:
                raise StorageConflict("Missing execution record.")
            if reevaluate and before.state == TaskState.EXECUTING:
                return Advance(TaskState.ENRICHING, replan=True)
            return Advance(TaskState.BLOCKED)
        target, _ = dispatch.outputs[-1]
        state = await self.broker.disposition(ctx, target)
        if status.settled is None:
            raise StorageConflict("The execution requires reconciliation.")
        if state == ExecutionState.COMPENSATED:
            evidence = (status.settled,)
            if item.task.state == TaskState.RECONCILING:
                if status.original.state != ExecutionState.COMPENSATED:
                    raise StorageConflict("The execution requires reconciliation.")
                if command.intent.plan.revision <= self.config.replans:
                    return Advance(TaskState.VALIDATING, outputs=evidence, replan=True)
            return Advance(TaskState.BLOCKED, outputs=evidence)
        if state != status.original.state or status.settled[0].id != target.id:
            raise StorageConflict("The execution changed during reconciliation.")
        if state == ExecutionState.VERIFIED:
            return Advance(
                None if item.task.state == TaskState.VALIDATING else TaskState.VALIDATING
            )
        if state in (ExecutionState.CANCELLED_BEFORE_SUBMIT, ExecutionState.FAILED_PRE_SUBMIT):
            return Advance(TaskState.BLOCKED)
        raise StorageConflict("The execution requires reconciliation.")
