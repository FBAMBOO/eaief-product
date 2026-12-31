"""Separate human review from the immutable delivery gate and its counters."""

from dataclasses import dataclass
from datetime import timedelta

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    DecideReview,
    HumanStep,
    IdempotencyEntry,
    JsonObject,
    PolicyDecision,
    ReviewDecision,
    Task,
    TaskState,
    WorkflowRun,
)
from eaief.model.policy import reference as permit_ref
from eaief.ports import SecurityUnit, transaction
from eaief.ports.delivery_storage import Decision, delivery_data
from eaief.ports.workflow import Advance, Step
from eaief.ports.workflow_storage import workflow_data
from eaief.services.policy.enforcement import Continuation
from eaief.services.requirements.store import reference
from eaief.services.task_knowledge import require_current
from eaief.services.verification.gate import confirm
from eaief.services.verification.read import DeliveryReader, RawDeliveryView
from eaief.services.workflow import WorkflowAccess


@dataclass(frozen=True)
class Reviewed:
    """Preserve the gate's assessment when reporting a separate human decision."""

    original: RawDeliveryView
    decision: Ref
    reviewer: str


async def escalation(unit: SecurityUnit, task: Ref, target: Ref, expected: str) -> Decision:
    data = await delivery_data(unit)
    if await data.head(task) != target:
        raise StorageConflict("This delivery has been superseded.")
    row = await data.get(target)
    if row.task != task or row.disposition != "escalated" or row.digest != expected:
        raise InvalidValue("Review requires an unchanged escalated delivery.")
    return row


def _fingerprint(command: DecideReview) -> str:
    return digest([command.created_by, command.model_dump(mode="json")])


async def _adverse(unit: SecurityUnit, delivery: Ref) -> bool:
    claims = await (await delivery_data(unit)).claims(delivery)
    return any(c.material and c.outcome in {"contradicted", "unsupported"} for c in claims)


async def _verify_decision(unit: SecurityUnit, step: HumanStep, decision: ReviewDecision) -> None:
    """Check the recorded decision independently of any outcome derived from it."""
    try:
        command = await (await unit.repository(DecideReview)).get(decision.command)
        eligible = await (await unit.repository(PolicyDecision)).get(step.eligibility)
    except MissingRecord as exc:
        raise StorageConflict("Missing review evidence.") from exc
    receipt = await (await unit.idempotency("workflow.review")).lookup(step.id)
    if (
        receipt is None
        or receipt.result != reference(decision)
        or receipt.fingerprint != _fingerprint(command)
    ):
        raise StorageConflict("The review receipt does not match the decision.")
    if (
        decision.step != reference(step)
        or decision.delivery != step.target
        or decision.delivery_digest != step.asked_digest
    ):
        raise StorageConflict("The stored review does not match the step.")
    if (
        command.step != reference(step)
        or command.task != step.task
        or command.delivery != step.target
        or command.delivery_digest != step.asked_digest
        or command.decision != decision.decision
        or command.reason != decision.reason
    ):
        raise StorageConflict("The stored review does not match the command.")
    if decision.created_by != command.created_by or command.created_by != eligible.principal:
        raise StorageConflict("The review author does not match the eligible reviewer.")
    if decision.decision == "release" and await _adverse(unit, decision.delivery):
        raise StorageConflict("The stored release conflicts with the material assessment.")


class Reviews:
    """Use existing raw read checks, then narrow review to a designated live reviewer."""

    def __init__(self, access: WorkflowAccess, reader: DeliveryReader) -> None:
        self.access = access
        self.reader = reader
        self.policy = reader.context.policy
        if self.policy.store is not access.store:
            raise InvalidValue("Review must use the workflow store.")

    async def _authorize(
        self,
        ctx: RequestContext,
        task: Ref,
        target: Ref,
        run: Ref,
        question: HumanStep | None = None,
    ) -> tuple[PolicyDecision, RawDeliveryView]:
        if (
            ctx.tenant != task.tenant
            or target.tenant != task.tenant
            or isinstance(ctx, Continuation)
            or any(
                c.principal == ctx.principal and c.tenant == ctx.tenant
                for c in self.access.coordinators
            )
        ):
            raise PolicyDenied()
        permit = await self.policy.enforce(ctx, "review.decide", target, bind_identity=True)
        # Reject ineligible actors before requesting any content, even when
        # ordinary access would independently allow them to read the raw answer.
        async with transaction(self.access.store, ctx, write=False) as unit:
            position = await (await unit.repository(WorkflowRun)).get(
                await (await workflow_data(unit)).head(run)
            )
            if ctx.principal == position.principal or position.task.id != task.id:
                raise PolicyDenied()
            if question is not None:
                eligible = await (await unit.repository(PolicyDecision)).get(question.eligibility)
                if (
                    eligible.principal != ctx.principal
                    or question.target != target
                    or question.task != task
                ):
                    raise PolicyDenied()
        view = await self.reader.read(ctx, task, target, raw=True)
        if not isinstance(view, RawDeliveryView) or view.raw_answer is None:
            raise PolicyDenied()
        if view.disposition != "escalated":
            raise InvalidValue("Only an escalation may be reviewed.")
        return permit, view

    async def prepare(
        self,
        reviewer: RequestContext,
        run: Ref,
        task: Ref,
        target: Ref,
        expected: str,
        lifetime: int,
    ) -> HumanStep:
        """Prepare a step for the configured reviewer. The stage publishes it under its fence."""
        if type(lifetime) is not int or lifetime <= 0:
            raise InvalidValue("A review requires a positive lifetime.")
        permit, _ = await self._authorize(reviewer, task, target, run)
        async with transaction(self.access.store, reviewer, write=False) as unit:
            position = await (await unit.repository(WorkflowRun)).get(
                await (await workflow_data(unit)).head(run)
            )
            if position.task.id != task.id or reviewer.principal == position.principal:
                raise PolicyDenied()
            await confirm(unit, reviewer, permit)
            await escalation(unit, task, target, expected)
            now = self.access.clock.now()
            return HumanStep(
                id=self.access.ids.new("hst"),
                tenant=task.tenant,
                revision=1,
                created_by=position.principal,
                created_at=now,
                task=task,
                run=run,
                stage="RUN-20",
                kind="review",
                target=target,
                asked_digest=expected,
                eligibility=permit_ref(permit),
                expires_at=min(position.deadline, now + timedelta(seconds=lifetime)),
                on_expiry="withhold",
                state="open",
            )

    async def _open(
        self, unit: SecurityUnit, ctx: RequestContext, step: HumanStep, permit: PolicyDecision
    ) -> None:
        await confirm(unit, ctx, permit)
        eligible = await (await unit.repository(PolicyDecision)).get(step.eligibility)
        position = await (await unit.repository(WorkflowRun)).get(
            await (await workflow_data(unit)).head(step.run)
        )
        if (
            eligible.principal != ctx.principal
            or eligible.action != "review.decide"
            or eligible.resource != step.target
            or eligible.effect != "permit"
            or ctx.principal == position.principal
        ):
            raise PolicyDenied()
        if (
            step.kind != "review"
            or step.state != "open"
            or position.waiting != reference(step)
            or step.task.id != position.task.id
            or self.access.clock.now() >= min(step.expires_at, position.deadline)
        ):
            raise StorageConflict("There is no open review for this delivery.")
        await escalation(unit, step.task, step.target, step.asked_digest)

    async def read(self, ctx: RequestContext, ref: Ref) -> RawDeliveryView:
        if ref.tenant != ctx.tenant:
            raise MissingRecord("Review unavailable.")
        async with transaction(self.access.store, ctx, write=False) as unit:
            step = await (await unit.repository(HumanStep)).get(ref)
        permit, view = await self._authorize(ctx, step.task, step.target, step.run, step)
        async with transaction(self.access.store, ctx, write=False) as unit:
            await self._open(unit, ctx, step, permit)
        return view

    async def decide(self, ctx: RequestContext, command: DecideReview) -> ReviewDecision:
        if (
            command.tenant != ctx.tenant
            or command.step.tenant != ctx.tenant
            or command.created_by != ctx.principal
            or command.revision != 1
        ):
            raise InvalidValue("Supply an author-bound review command.")
        async with transaction(self.access.store, ctx, write=False) as unit:
            bound = await (await unit.repository(HumanStep)).get(command.step)
        permit, _ = await self._authorize(ctx, command.task, command.delivery, bound.run, bound)
        fingerprint = _fingerprint(command)
        async with transaction(self.access.store, ctx) as unit:
            await confirm(unit, ctx, permit)
            bindings = await unit.idempotency("workflow.review")
            prior = await bindings.lookup(command.step.id)
            if prior is not None:
                if prior.fingerprint != fingerprint:
                    raise StorageConflict("This step already has a decision.")
                recorded = await (await unit.repository(ReviewDecision)).get(prior.result)
                await _verify_decision(unit, bound, recorded)
                return recorded
            step = await (await unit.repository(HumanStep)).get(command.step)
            if (step.task, step.target, step.asked_digest) != (
                command.task,
                command.delivery,
                command.delivery_digest,
            ):
                raise StorageConflict("The decision does not match the question.")
            await self._open(unit, ctx, step, permit)
            if command.decision == "release" and await _adverse(unit, command.delivery):
                raise PolicyDenied("The gate found an adverse material assessment.")
            if command.decision == "release":
                await require_current(unit, command.task)
            decision = ReviewDecision(
                id=self.access.ids.new("rvd"),
                tenant=ctx.tenant,
                revision=1,
                created_by=ctx.principal,
                created_at=self.access.clock.now(),
                command=reference(command),
                step=command.step,
                delivery=command.delivery,
                delivery_digest=command.delivery_digest,
                decision=command.decision,
                reason=command.reason,
                policy=permit_ref(permit),
            )
            await (await unit.repository(DecideReview)).append(command, 0)
            await (await unit.repository(ReviewDecision)).append(decision, 0)
            await bindings.bind(
                IdempotencyEntry(
                    key=command.step.id, fingerprint=fingerprint, result=reference(decision)
                )
            )
            await self.policy.change_record(
                unit,
                ctx,
                permit,
                JsonObject({"review": decision.id, "step": step.id, "decision": decision.decision}),
            )
            await (await workflow_data(unit)).leased_until(step.run, self.access.clock.now())
            return decision

    async def released(self, ctx: RequestContext, decision_ref: Ref) -> Reviewed:
        async with transaction(self.access.store, ctx, write=False) as unit:
            decision = await (await unit.repository(ReviewDecision)).get(decision_ref)
            step = await (await unit.repository(HumanStep)).get(decision.step)
            first = await (await unit.repository(WorkflowRun)).get(step.run)
            current = await (await unit.repository(WorkflowRun)).get(
                await (await workflow_data(unit)).head(step.run)
            )
            task = await (await unit.repository(Task)).get(current.task)
            if (
                ctx.principal != first.principal
                or decision.decision != "release"
                or task.review != decision_ref
                or task.outcome != "released_by_review"
            ):
                raise MissingRecord("No review release.")
            await _verify_decision(unit, step, decision)
            # A superseded delivery is refused before the raw read and its policy decision.
            await escalation(unit, step.task, decision.delivery, decision.delivery_digest)
        view = await self.reader.read(ctx, step.task, step.target, raw=True)
        if not isinstance(view, RawDeliveryView) or view.raw_answer is None:
            raise MissingRecord("No review release.")
        # The delivery may be superseded during the read: confirm it again before returning.
        async with transaction(self.access.store, ctx, write=False) as unit:
            await escalation(unit, step.task, decision.delivery, decision.delivery_digest)
        return Reviewed(view, decision_ref, decision.created_by)


async def close_review(step: Step) -> Advance:
    """Resolve a review under the task fence without modifying its gate."""
    address = step.run.waiting
    if address is None or step.task.state != TaskState.VALIDATING:
        raise InvalidValue("Expected a review during validation.")
    opened = await (await step.unit.repository(HumanStep)).get(address)
    if opened.kind != "review" or opened.task.id != step.task.id or opened.run.id != step.run.id:
        raise InvalidValue("Invalid review target.")
    await escalation(step.unit, opened.task, opened.target, opened.asked_digest)
    prior = await (await step.unit.idempotency("workflow.review")).lookup(opened.id)
    if prior is None:
        return Advance(TaskState.PARTIAL, outcome="review_expired", delivery=opened.target)
    decision = await (await step.unit.repository(ReviewDecision)).get(prior.result)
    await _verify_decision(step.unit, opened, decision)
    return Advance(
        TaskState.PARTIAL,
        outcome="released_by_review" if decision.decision == "release" else "withheld_by_review",
        outputs=((prior.result, decision.digest),),
        delivery=decision.delivery,
        review=prior.result,
    )
