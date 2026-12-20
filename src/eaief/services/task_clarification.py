"""Bind a requester's untrusted reply to one outstanding, published question."""

from dataclasses import replace
from datetime import timedelta
from typing import Any

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    ClarifyTask,
    HumanStep,
    IdempotencyEntry,
    JsonObject,
    SufficiencyReport,
    Task,
    TaskSpecification,
    TaskState,
    WorkflowRun,
)
from eaief.model.policy import reference as permit_ref
from eaief.ports import SecurityUnit
from eaief.ports.workflow import Advance, Step
from eaief.ports.workflow_storage import workflow_data
from eaief.services.policy.enforcement import Continuation
from eaief.services.requirements import Requirements
from eaief.services.requirements.publication import PublishedGate, latest_gate
from eaief.services.requirements.store import reference
from eaief.services.verification.gate import confirm
from eaief.services.workflow import WorkflowAccess


def _fingerprint(command: ClarifyTask) -> str:
    return digest(command.model_dump(mode="json"))


def _field(report: SufficiencyReport) -> str | None:
    """The one structured field a question asks for, or None if the sentence names none."""
    if not report.awaited_input:
        return None
    field = report.awaited_input[0].removeprefix("Clarify field ").removesuffix(".")
    if (
        not field
        or report.awaited_input[0] != f"Clarify field {field}."
        or field in TaskSpecification.model_fields
    ):
        return None
    return field


def _produced(previous: TaskSpecification, field: str, answer: str) -> dict[str, Any]:
    """The content an answer produces: the previous one with the field set and its doubt gone."""
    fields = previous.fields.unpack() if previous.fields is not None else {}
    values = {k: getattr(previous, k) for k in TaskSpecification.model_fields if k != "digest"}
    values.update(
        fields=JsonObject(fields | {field: answer}),
        ambiguities=tuple(a for a in previous.ambiguities if a.field != field),
    )
    return values


async def _question(
    unit: SecurityUnit, task: Ref, target: Ref
) -> tuple[TaskSpecification, str, str]:
    report = await (await unit.repository(SufficiencyReport)).get(target)
    if (
        report.task != task
        or report.decision != "awaiting_input"
        or not report.awaited_input
        or not report.stage
    ):
        raise InvalidValue("A current question is required.")
    current = await latest_gate(unit, task, report.stage)
    if not isinstance(current, PublishedGate) or not current.current or current.report != report:
        raise StorageConflict("The question has changed.")
    field = _field(report)
    if field is None:
        raise InvalidValue("The requested field needs a structured specification.")
    return (
        current.specification,
        field,
        digest([report.digest, current.specification.digest, field]),
    )


class Clarifications:
    """Only the authenticated requester may fill an outstanding field."""

    def __init__(
        self, access: WorkflowAccess, requirements: Requirements, *, lifetime: int
    ) -> None:
        if (
            type(lifetime) is not int
            or lifetime <= 0
            or requirements.policy.store is not access.store
        ):
            raise ConfigurationError("Configure clarification expiry and a shared workflow store.")
        self.access, self.requirements, self.lifetime = access, requirements, lifetime

    async def prepare(self, ctx: RequestContext, run: Ref, task: Ref, target: Ref) -> HumanStep:
        async with self.access.open(ctx, "clarify", run, write=False) as (unit, permit):
            row = await (await unit.repository(WorkflowRun)).get(
                await (await workflow_data(unit)).head(run)
            )
            if ctx.principal != row.principal or row.task.id != task.id:
                raise PolicyDenied()
            spec, _, asked = await _question(unit, task, target)
            active = await (await unit.repository(Task)).get(row.task)
            if active.specification != reference(spec) or active.state != TaskState.ENRICHING:
                raise StorageConflict("The specification has changed.")
            now = self.access.clock.now()
            return HumanStep(
                id=self.access.ids.new("hst"),
                tenant=ctx.tenant,
                revision=1,
                created_by=ctx.principal,
                created_at=now,
                task=task,
                run=run,
                stage="RUN-11",
                kind="clarification",
                target=target,
                asked_digest=asked,
                eligibility=permit_ref(permit),
                expires_at=min(row.deadline, now + timedelta(seconds=self.lifetime)),
                on_expiry="block",
                state="open",
            )

    async def answer(self, ctx: RequestContext, command: ClarifyTask) -> TaskSpecification:
        if ctx.tenant != command.tenant or ctx.tenant != command.task.tenant:
            raise MissingRecord("Question unavailable.")
        if (
            isinstance(ctx, Continuation)
            or command.created_by != ctx.principal
            or command.revision != 1
        ):
            raise PolicyDenied()
        address = Ref("other_registered", command.question, 1, ctx.tenant)
        policy = self.requirements.policy
        permit = await policy.enforce(ctx, "workflow.clarify", address, bind_identity=True)
        fingerprint = _fingerprint(command)
        child = replace(ctx, request_id=digest(["clarification", command.question]))

        async def answer_in(unit: SecurityUnit) -> TaskSpecification:
            await confirm(unit, ctx, permit)
            question = await (await unit.repository(HumanStep)).get(address)
            data = await workflow_data(unit)
            row = await (await unit.repository(WorkflowRun)).get(await data.head(question.run))
            if row.principal != ctx.principal:
                raise PolicyDenied()
            if (
                row.waiting != address
                or question.task != command.task
                or question.kind != "clarification"
                or question.state != "open"
                or self.access.clock.now() >= min(question.expires_at, row.deadline)
            ):
                raise StorageConflict("The question is no longer open.")
            previous, field, asked = await _question(unit, question.task, question.target)
            current = await (await unit.repository(Task)).get(row.task)
            if (
                current.state != TaskState.WAITING_HUMAN
                or current.specification != reference(previous)
                or question.asked_digest != asked
            ):
                raise StorageConflict("The active request has changed.")
            values = _produced(previous, field, command.answer)
            values.update(
                revision=previous.revision + 1,
                created_by=ctx.principal,
                created_at=self.access.clock.now(),
            )
            updated = TaskSpecification(**values)
            await (await unit.repository(ClarifyTask)).append(command, 0)
            answers = await unit.idempotency("workflow.clarification")
            await answers.bind(
                IdempotencyEntry(
                    key=question.id, fingerprint=fingerprint, result=reference(command)
                )
            )
            revisions = await unit.idempotency("workflow.clarified")
            await revisions.bind(
                IdempotencyEntry(
                    key=question.id, fingerprint=fingerprint, result=reference(updated)
                )
            )
            await self.access.record(
                unit, ctx, permit, (reference(question), reference(command), reference(updated))
            )
            await data.leased_until(question.run, self.access.clock.now())
            return updated

        return await self.requirements.specifications.submit_bound(
            child, command.task, fingerprint, answer_in
        )


async def close_clarification(step: Step) -> Advance:
    """Only an accepted receipt advances the specification pointer on the task edge."""
    if step.task.state != TaskState.WAITING_HUMAN or step.run.waiting is None:
        raise InvalidValue("Expected a suspended clarification.")
    question = await (await step.unit.repository(HumanStep)).get(step.run.waiting)
    if (
        question.kind != "clarification"
        or question.run.id != step.run.id
        or question.task.id != step.task.id
    ):
        raise StorageConflict("The clarification is for another task.")
    receipt = await (await step.unit.idempotency("workflow.clarification")).lookup(question.id)
    entry = await (await step.unit.idempotency("workflow.clarified")).lookup(question.id)
    if entry is None:
        if receipt is not None:
            raise StorageConflict("Missing clarification revision.")
        report = await (await step.unit.repository(SufficiencyReport)).get(question.target)
        return Advance(TaskState.BLOCKED, outputs=((question.target, report.digest),))
    if receipt is None:
        raise StorageConflict("Missing clarification receipt.")
    if receipt.fingerprint != entry.fingerprint:
        raise StorageConflict("Inconsistent clarification bindings.")
    try:
        command = await (await step.unit.repository(ClarifyTask)).get(receipt.result)
    except MissingRecord as exc:
        raise StorageConflict("Missing clarification command.") from exc
    if (
        command.question != question.id
        or command.task != question.task
        or _fingerprint(command) != receipt.fingerprint
    ):
        raise StorageConflict("The answer does not match the clarification receipt.")
    spec = await (await step.unit.repository(TaskSpecification)).get(entry.result)
    if (
        spec.id != step.task.specification.id
        or spec.revision != step.task.specification.revision + 1
    ):
        raise StorageConflict("The answer is for another specification.")
    # The specification is the one the command produced: the previous content with the asked
    # field set to the answer, written by the command's author, who is the run's principal.
    previous = await (await step.unit.repository(TaskSpecification)).get(step.task.specification)
    field = _field(await (await step.unit.repository(SufficiencyReport)).get(question.target))
    if (
        field is None
        or spec.digest != TaskSpecification(**_produced(previous, field, command.answer)).digest
        or command.created_by != step.run.principal
        or spec.created_by != step.run.principal
    ):
        raise StorageConflict("The specification is not the one the answer produced.")
    return Advance(
        TaskState.ENRICHING, outputs=((entry.result, spec.digest),), specification=entry.result
    )
