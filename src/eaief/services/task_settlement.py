"""Read cancellation evidence without reconstructing a worker or invoking a stage."""

from collections.abc import Iterable
from dataclasses import asdict, replace
from typing import TypeVar

from eaief.kernel.errors import MissingRecord, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    ActionIntent,
    Approval,
    ApprovalRequest,
    Execution,
    Plan,
    Receipt,
    StageCheckpoint,
    Task,
    WorkflowRun,
)
from eaief.ports import Repository, SecurityUnit
from eaief.ports.action_storage import ActionLink, action_data
from eaief.ports.storage import BulkReader
from eaief.ports.workflow import Settlement
from eaief.ports.workflow_storage import proposed_action
from eaief.services.execution.effects import standing_effects
from eaief.services.execution.journal import Point, execution_ref
from eaief.services.planning import action_digest
from eaief.services.requirements.store import reference
from eaief.services.task_layout import History, recognise


async def disposition(unit: SecurityUnit, run: WorkflowRun, task: Task) -> Settlement | None:
    """Distinguish an unknown layout from a known one with incomplete action evidence."""
    history = await recognise(unit, run, task)
    if history is None:
        return None
    try:
        if history.layout.roles is None:
            return await _analysis(unit, history, task)
        return await _action(unit, run, task, history)
    except (MissingRecord, StorageConflict):
        # The reader grants no permission to repair a broken evidence chain.
        return Settlement()


async def _action(unit: SecurityUnit, run: WorkflowRun, task: Task, history: History) -> Settlement:
    assert history.layout.roles
    propose, dispatch, _settle = history.layout.roles
    steps = history.steps
    anchor = replace(run.task, revision=1)
    epoch = await (await unit.security()).get("workflow-reopened", run.id)
    iteration = (
        task.specification.revision - 1 + (int(str(epoch.unpack()["revision"])) if epoch else 0)
    )
    plan = steps.get(propose)
    admission = steps.get("RUN-15")
    step = steps.get(dispatch)
    before = task.state in ("executing", "cancel_requested")
    if (
        plan is None
        or plan.iteration != iteration
        or admission is None
        or admission.iteration // 2 != iteration
        or admission.outcome != "advanced"
        or before != (step is None)
        or (step and step.iteration != iteration)
    ):
        return Settlement()
    request = await proposed_action(unit, plan, anchor)
    intent = request.intent
    data = await action_data(unit)
    key = await data.get("intent-key", intent.idempotency_key, 1)
    identity = await data.get("intent-identity", intent.id, 1)
    if not key or not identity or key.target != identity.target or key.target != reference(intent):
        return Settlement()
    bound = await (await unit.repository(ActionIntent)).get(key.target)
    if (
        bound.task != anchor
        or bound.plan != intent.plan
        or bound.action_digest != action_digest(intent)
        or action_digest(bound) != bound.action_digest
        or bound.idempotency_key != request.idempotency_key
        or (await (await unit.repository(Plan)).get(intent.plan)).task != anchor
    ):
        return Settlement()

    link = await data.get("intent-execution", bound.id, bound.revision)
    if link is None:
        # Only a published refusal binds the proposal without a broker execution.
        # The proposal alone is also present on the way into an unfinished queue call.
        if (
            step
            and step.outcome == "advanced"
            and task.state == "validating"
            and _settle not in steps
            and step.outputs == ((run.task, task.digest), (reference(request), request.digest))
            and not any(
                row.intent == key.target or row.idempotency_key == request.idempotency_key
                for row in await (await unit.repository(Execution)).list()
            )
            and not any(
                not prior.settled
                for prior in await standing_effects(unit, anchor, request.idempotency_key)
            )
        ):
            return Settlement(
                proof=((reference(request), request.digest), (reference(step), step.digest))
            )
        return Settlement()
    parent, journal = await _head(unit, link.target)
    if (
        parent.compensates
        or parent.intent != key.target
        or parent.plan != intent.plan
        or parent.idempotency_key != request.idempotency_key
    ):
        return Settlement()
    held = Settlement(execution_ref(parent))
    if not journal or (step is not None and not await _published(unit, step, parent)):
        return held
    child = await data.latest("execution-compensation", parent.id)
    if child:
        reversal, reverse_journal = await _head(unit, child.target)
        if reversal.compensates is None or reversal.compensates.id != parent.id:
            return held
        pending = Settlement(execution_ref(reversal))
        if not reverse_journal:
            return pending
        original = await (await unit.repository(Execution)).get(reversal.compensates)
        reverse_intent = await (await unit.repository(ActionIntent)).get(reversal.intent)
        if (
            original.intent != parent.intent
            or original.plan != parent.plan
            or reversal.plan != parent.plan
            or reverse_intent.task != anchor
            or reverse_intent.plan != reversal.plan
            or reverse_intent.idempotency_key != reversal.idempotency_key
            or parent.state not in ("verified", "compensated")
            or await data.get("compensation-manual", parent.id, 1)
        ):
            return pending
        matched = await _receipt(unit, reversal, reverse_journal)
        if matched is None:
            return pending
        return Settlement(
            proof=(
                (reference(request), request.digest),
                (execution_ref(parent), parent.digest),
                (execution_ref(reversal), reversal.digest),
                matched,
            )
        )
    if await data.get("compensation-manual", parent.id, 1):
        return held
    if _settle in steps:
        mark = steps[_settle]
        if (
            task.state != "validating"
            or mark.outcome != "advanced"
            or mark.iteration != iteration
            or mark.next_stage != "RUN-18"
            or not step
            or mark.inputs != step.outputs[:1]
        ):
            return held
    proof = ((reference(request), request.digest), (execution_ref(parent), parent.digest))
    if parent.state in ("cancelled_before_submit", "failed_pre_submit"):
        if _stopped(parent, journal):
            return Settlement(proof=proof)
        return held
    receipt = await _receipt(unit, parent, journal)
    if receipt is None:
        return held
    return Settlement(proof=(*proof, receipt))


async def _head(unit: SecurityUnit, target: Ref) -> tuple[Execution, tuple[ActionLink, ...]]:
    """Retain the execution for the view even when the journal cannot prove closure."""
    rows = await (await unit.repository(Execution)).history(target.id)
    if not rows or target != replace(execution_ref(rows[-1]), revision=target.revision):
        raise StorageConflict("Missing execution journal.")
    head = rows[-1]
    data = await action_data(unit)
    latest = await data.latest("execution-journal", target.id)
    if (
        len(rows) != head.revision
        or target.revision > head.revision
        or latest is None
        or latest.sequence != head.revision
        or latest.target != execution_ref(head)
    ):
        return head, ()
    entries = []
    for revision, row in enumerate(rows, start=1):
        expected = replace(target, revision=revision)
        if execution_ref(row) != expected:
            return head, ()
        entry = await data.get("execution-journal", target.id, revision)
        if entry is None or entry.sequence != revision or entry.target != expected:
            return head, ()
        entries.append(entry)
    return head, tuple(entries)


async def _published(unit: SecurityUnit, step: StageCheckpoint, parent: Execution) -> bool:
    if len(step.outputs) != 2:
        return False
    ref, value = step.outputs[-1]
    if ref.kind != "execution" or ref.id != parent.id:
        return False
    saved = await (await unit.repository(Execution)).get(ref)
    return (
        saved.digest == value
        and saved.intent == parent.intent
        and saved.plan == parent.plan
        and saved.idempotency_key == parent.idempotency_key
        and not saved.compensates
    )


async def _receipt(
    unit: SecurityUnit, row: Execution, journal: tuple[ActionLink, ...]
) -> tuple[Ref, str] | None:
    """Match the verified journal entry to its readback and the admitted intent."""
    if row.state != "verified":
        return None
    data = await action_data(unit)
    latest = await data.latest("execution-receipt", row.id)
    if latest is None:
        return None
    receipt = await (await unit.repository(Receipt)).get(latest.target)
    bound = await (await unit.repository(ActionIntent)).get(row.intent)
    if receipt.execution.revision + 2 != row.revision:
        return None
    observed, settled = journal[-2:]
    if (
        receipt.execution != replace(execution_ref(row), revision=receipt.execution.revision)
        or latest.target != Ref("receipt", receipt.id, receipt.revision, receipt.tenant)
        or receipt.comparison != "match"
        or not receipt.evidence
        or not receipt.effect_digest == receipt.expected_effect == bound.expected_effect
        or observed.document.unpack().get("point") != Point.READBACK_OBSERVED
        or settled.document.unpack().get("point") != Point.SETTLED
        or any(
            link.document.unpack().get("detail") != {"receipt": asdict(latest.target)}
            for link in (observed, settled)
        )
        or settled.target != execution_ref(row)
    ):
        return None
    return latest.target, receipt.digest


_Record = TypeVar("_Record", Plan, Execution)


async def _prefetch(repo: Repository[_Record], refs: Iterable[Ref]) -> dict[Ref, _Record]:
    if not isinstance(repo, BulkReader):
        return {}
    keys = tuple(dict.fromkeys(refs))
    if not keys:
        return {}
    rows: dict[Ref, _Record] = await repo.get_many(keys)
    hits: dict[Ref, _Record] = {}
    for ref in keys:
        row = rows.get(ref)
        if not isinstance(row, (Plan, Execution)):
            continue
        kind = "plan" if isinstance(row, Plan) else "execution"
        if Ref(kind, row.id, row.revision, row.tenant) == ref:
            hits[ref] = row
    return hits


async def _exact(repo: Repository[_Record], hits: dict[Ref, _Record], ref: Ref) -> _Record:
    if ref in hits:
        return hits[ref]
    return await repo.get(ref)


async def _analysis(unit: SecurityUnit, history: History, task: Task) -> Settlement:
    """Only a recognised no-action path can establish structural absence."""
    validation = history.steps.get("RUN-18")
    if (
        task.state != "validating"
        or validation is None
        or validation.outputs[0] != (reference(task), task.digest)
    ):
        return Settlement()
    plans = await unit.repository(Plan)
    executions = await unit.repository(Execution)
    # Keep list order and short circuits. An omitted key is never evidence of absence.
    rows = await executions.list()
    plans_by_ref = await _prefetch(plans, (row.plan for row in rows))
    for row in rows:
        if (await _exact(plans, plans_by_ref, row.plan)).task.id == task.id:
            return Settlement(execution_ref(row))

    receipts = await (await unit.repository(Receipt)).list()
    saved_by_ref = await _prefetch(executions, (receipt.execution for receipt in receipts))
    plans_by_ref = await _prefetch(plans, (saved.plan for saved in saved_by_ref.values()))
    for receipt in receipts:
        saved = await _exact(executions, saved_by_ref, receipt.execution)
        if (await _exact(plans, plans_by_ref, saved.plan)).task.id == task.id:
            return Settlement()

    ballots = await (await unit.repository(ApprovalRequest)).list()
    plans_by_ref = await _prefetch(plans, (ballot.binding.plan for ballot in ballots))
    for ballot in ballots:
        if (await _exact(plans, plans_by_ref, ballot.binding.plan)).task.id == task.id:
            return Settlement()

    approvals = await (await unit.repository(Approval)).list()
    plans_by_ref = await _prefetch(plans, (approval.binding.plan for approval in approvals))
    for approval in approvals:
        if (await _exact(plans, plans_by_ref, approval.binding.plan)).task.id == task.id:
            return Settlement()
    return Settlement(proof=((reference(validation), validation.digest),))


def _stopped(row: Execution, journal: tuple[ActionLink, ...]) -> bool:
    """Prove an uninterrupted queue history ending before any permission to send."""
    for link in journal:
        revision = link.sequence
        point = link.document.unpack().get("point")
        if revision == 1:
            if point != Point.QUEUED:
                return False
        elif revision == row.revision:
            return point == (
                Point.CANCEL_OBSERVED
                if row.state == "cancelled_before_submit"
                else Point.PRE_SUBMIT_STOPPED
            )
        elif point not in (Point.LEASE_ACQUIRED, Point.PRE_SUBMIT_STOPPED):
            return False
    return False
