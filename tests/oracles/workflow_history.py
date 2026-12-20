"""Independent checks on a committed workflow, using only persisted evidence."""

import json
from collections import Counter
from fractions import Fraction
from itertools import pairwise

from sqlalchemy import select

from eaief.adapters.storage.schema import audit_entries, outbox, revisions
from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.model import (
    Event,
    HumanStep,
    ModeDecision,
    Operation,
    OriginalPrompt,
    PolicyAuditRecord,
    RequestEnvelope,
    Reservation,
    StageCheckpoint,
    Task,
    TaskSpecification,
    WorkflowRun,
)
from eaief.ports import transaction
from eaief.ports.budget_storage import budget_data
from eaief.ports.context_storage import context_data
from eaief.ports.delivery_storage import delivery_data

KIT = ("scope", "assess", "finish")
ANALYSIS = tuple(f"RUN-{i:02}" for i in (1, 2, 3, 4, 5, 8, 11, 12, 13, 18, 19, 20, 21))


def action_stages(approval):
    action = ("RUN-14", "RUN-15") + (("RUN-15",) if approval else ()) + ("RUN-16", "RUN-17")
    start = ANALYSIS.index("RUN-18")
    return ANALYSIS[:start] + action + ANALYSIS[start:]


def unconditional_digest(prompt, specification):
    """One answer key for the live uninterrupted run and all independent restarts."""
    return digest(
        {
            "prompt": prompt.digest,
            "specification": specification.digest,
            "states": [
                "received",
                "scoped",
                "enriching",
                "planning",
                "executing",
                "validating",
                "completed",
            ],
            "outcome": "released",
            "status": "completed",
            "stages": [
                (name, "completed" if name == "RUN-21" else "advanced")
                for name in action_stages(False)
            ],
        }
    )


async def _check_addresses(unit, tenant, marks, delivery):
    links = [link for mark in marks for link in (*mark.inputs, *mark.outputs)]
    assert links
    query = select(revisions).where(
        revisions.c.tenant == tenant,
        revisions.c.identifier.in_({address.id for address, _ in links}),
    )
    stored = {}
    for row in (await unit.scope.db.execute(query)).mappings():
        key = (row["identifier"], row["revision"])
        assert key not in stored
        stored[key] = row
    for address, saved in links:
        assert address.tenant == tenant
        if address.kind == "context":
            package = await (await context_data(unit)).get(address)
            assert package.digest == saved
            continue
        if address == delivery:
            released = await (await delivery_data(unit)).get(address)
            assert released.digest == saved
            continue
        row = stored[address.id, address.revision]
        data = json.loads(row["wire"])
        assert (data["tenant"], data["id"], data["revision"]) == (
            tenant,
            address.id,
            address.revision,
        )
        content = {
            k: v
            for k, v in data.items()
            if k not in {"tenant", "id", "revision", "digest", "created_at", "created_by"}
        }
        assert digest(content) == saved == data["digest"] == row["digest"], address


async def _check_audits(unit, tenant, marks):
    assert await (await unit.audit()).verify() > 0
    query = select(audit_entries.c.wire).where(audit_entries.c.tenant == tenant)
    counts = Counter()
    for wire in (await unit.scope.db.execute(query)).scalars():
        if json.loads(wire).get("action") in {
            "workflow.stage.committed",
            "workflow.create.committed",
        }:
            entry = PolicyAuditRecord.model_validate_json(wire)
            for record in entry.details.unpack()["records"]:
                counts[Ref(**record)] += 1
    for mark in marks:
        assert counts[Ref("other_registered", mark.id, mark.revision, tenant)] == 1, mark.stage


async def _check_edges(unit, tenant, history, marks, *, reopened=False, cancelled=False):
    task = history[-1]
    query = select(outbox.c.wire).where(outbox.c.tenant == tenant, outbox.c.subject == task.id)
    edges = {}
    for wire in (await unit.scope.db.execute(query)).scalars():
        event = Event.model_validate_json(wire)
        if event.type.startswith("eaief.task.") and "_to_" in event.type:
            assert event.id not in edges
            edges[event.id] = event
    # Every revision after the first needs one matching transition, including
    # intermediate states. Repeating a state pair on a later round is legitimate.
    transitions = [
        f"eaief.task.{prior.state}_to_{current.state}.v1" for prior, current in pairwise(history)
    ]
    assert transitions and Counter(transitions) == Counter(e.type for e in edges.values())
    linked = set()
    for mark in marks:
        before = mark.inputs[0][0]
        after = mark.outputs[0][0]
        if before.kind != "task":
            continue
        assert before.id == after.id == task.id and after.kind == "task"
        recorded = []
        for ref in mark.events:
            if ref.id in edges:
                assert ref.id not in linked
                linked.add(ref.id)
                event = edges[ref.id]
                assert ref == Ref("event", event.id, event.revision, tenant)
                recorded.append(event.type)
        assert recorded == transitions[before.revision - 1 : after.revision - 1], mark.stage
    if reopened:
        # The explicit resume command owns exactly one transition between checkpoints.
        (extra,) = set(edges) - linked
        assert edges[extra].type == "eaief.task.blocked_to_enriching.v1"
        linked.add(extra)
    if cancelled:
        # The cancel command writes no checkpoint and owns exactly the last transition.
        (extra,) = set(edges) - linked
        assert edges[extra].type == transitions[-1] and history[-1].state == "cancelled"
        assert edges[extra].data.previous == history[-2].state
        linked.add(extra)
    assert linked == set(edges)


async def _check_spend(unit, task):
    """Sum the latest reservations once, including charges against shared budgets."""
    rows = await (await unit.repository(Reservation)).list()
    grants = [r for r in rows if r.task and r.task.id == task.id]
    assert grants and all(r.state in ("settled", "expired") for r in grants)
    accounts = await budget_data(unit)
    identifiers = {b.id for grant in grants for b in grant.budgets}
    assert identifiers
    for identifier in identifiers:
        account = await accounts.account(identifier)
        spent = Fraction(0)
        held = Fraction(0)
        for row in rows:
            if not any(b.id == identifier for b in row.budgets):
                continue
            bound = Fraction(row.exact_amount or row.amount)
            if row.state == "reserved":
                held += bound
            if row.state == "settled":
                spent += bound if row.observed is None else Fraction(row.observed)
        assert (held, spent) == (account.held, account.spent)
    return grants


async def _receipts(unit, task):
    """Resolve each observed action back to this exact task through its plan."""
    from eaief.model import ActionIntent, Execution, Plan, Receipt

    receipts = await (await unit.repository(Receipt)).list()
    executions = await (await unit.repository(Execution)).list()
    seen = set()
    for receipt in receipts:
        execution = await (await unit.repository(Execution)).get(receipt.execution)
        intent = await (await unit.repository(ActionIntent)).get(execution.intent)
        plan = await (await unit.repository(Plan)).get(execution.plan)
        assert intent.plan == execution.plan and intent.task == plan.task
        source = await (await unit.repository(Task)).get(plan.task)
        assert (source.id, source.run, source.request) == (task.id, task.run, task.request)
        assert intent.idempotency_key == execution.idempotency_key
        seen.add(execution.id)
    assert {e.id for e in executions if e.state == "verified"} <= seen
    return len(receipts)


async def suspended_history(store, ctx, view, expected, steps, *, reopened=False):
    """Compare the interrupted prefix with a declared route before any subsequent drive."""
    async with transaction(store, ctx, write=False) as unit:
        run = view.operation.run
        head = (await (await unit.repository(WorkflowRun)).history(run.id))[-1]
        op = await (await unit.repository(Operation)).get(head.operation)
        history = await (await unit.repository(Task)).history(head.task.id)
        task = history[-1]
        assert op == view.operation and op.run == task.run == run
        assert op.status == "running" and op.result is None and op.task == head.task
        assert task == view.task and task.outcome is None and task.delivery is None
        assert task.revision == head.task.revision == len(history)
        marks = sorted(
            (m for m in await (await unit.repository(StageCheckpoint)).list() if m.run == run),
            key=lambda m: m.sequence,
        )
        assert tuple(m.stage for m in marks) == expected
        assert all(a.sequence < b.sequence for a, b in pairwise(marks))
        assert len({(m.stage, m.iteration, m.attempt) for m in marks}) == len(marks)
        assert marks[-1].outputs[0] == (head.task, task.digest)
        for prior, current in pairwise(marks):
            if reopened and prior.stage == "RUN-11" and current.stage == "RUN-05":
                assert current.inputs[0][0].revision == prior.outputs[0][0].revision + 1
                continue
            assert prior.next_stage == current.stage
            if current.stage != "RUN-03":
                assert prior.outputs[0] == current.inputs[0]
        await _check_addresses(unit, ctx.tenant, marks, None)
        await _check_audits(unit, ctx.tenant, marks)
        await _check_edges(unit, ctx.tenant, history, marks, reopened=reopened)
        humans = await (await unit.repository(HumanStep)).list()
        assert Counter((h.kind, h.state) for h in humans if h.run == run) == Counter(steps)
        assert all(h.task.id == task.id for h in humans if h.run == run)
        assert task.mode_decision
        modes = []
        address = task.mode_decision
        while address:
            row = await (await unit.repository(ModeDecision)).get(address)
            assert row.task.id == task.id and row not in modes
            modes.append(row)
            address = row.previous
        assert tuple(modes) == view.modes
        await _receipts(unit, task)
        if any(
            g.task and g.task.id == task.id
            for g in await (await unit.repository(Reservation)).list()
        ):
            await _check_spend(unit, task)


async def cancelled_history(store, ctx, run, expected):
    """Rebuild a run cancelled by its requester: checkpoints, addresses, audits and edges."""
    async with transaction(store, ctx, write=False) as unit:
        head = (await (await unit.repository(WorkflowRun)).history(run.id))[-1]
        operation = await (await unit.repository(Operation)).get(head.operation)
        history = await (await unit.repository(Task)).history(head.task.id)
        task = history[-1]
        assert (operation.status, operation.problem_code) == ("cancelled", "cancelled")
        assert operation.run == run == task.run and head.task == operation.task
        assert (task.state, task.transition_reason) == ("cancelled", "cancellation")
        assert [row.revision for row in history] == list(range(1, task.revision + 1))
        assert task.outcome is None and task.delivery is None
        marks = sorted(
            (m for m in await (await unit.repository(StageCheckpoint)).list() if m.run == run),
            key=lambda m: m.sequence,
        )
        assert tuple(m.stage for m in marks) == expected
        assert all(a.sequence < b.sequence for a, b in pairwise(marks))
        for prior, current in pairwise(marks):
            assert prior.next_stage == current.stage
        await _check_addresses(unit, ctx.tenant, marks, None)
        await _check_audits(unit, ctx.tenant, marks)
        await _check_edges(unit, ctx.tenant, history, marks, cancelled=True)
        return operation, task


async def completed_history(store, ctx, run, expected):
    """Read one uninterrupted or recovered path with no manual restarts or retries."""
    async with transaction(store, ctx, write=False) as unit:
        head = (await (await unit.repository(WorkflowRun)).history(run.id))[-1]
        operation = await (await unit.repository(Operation)).get(head.operation)
        history = await (await unit.repository(Task)).history(head.task.id)
        task = history[-1]
        assert operation.status == "completed" and operation.run == run == task.run
        assert (
            head.task
            == operation.result
            == operation.task
            == Ref("task", task.id, task.revision, ctx.tenant)
        )
        assert [row.revision for row in history] == list(range(1, task.revision + 1))
        checkpoints = await (await unit.repository(StageCheckpoint)).list()
        marks = sorted((m for m in checkpoints if m.run == run), key=lambda m: m.sequence)
        assert tuple(m.stage for m in marks) == expected
        assert all(a.sequence < b.sequence for a, b in pairwise(marks))
        assert len({(m.stage, m.iteration, m.attempt) for m in marks}) == len(marks)
        assert [m.next_stage for m in marks] == [*expected[1:], None]
        assert marks[-1].outcome == "completed" and marks[-1].outputs[0] == (head.task, task.digest)
        for prior, current in pairwise(marks):
            if current.stage != "RUN-03":
                assert prior.outputs[0] == current.inputs[0]
        await _check_addresses(unit, ctx.tenant, marks, task.delivery)
        await _check_audits(unit, ctx.tenant, marks)
        await _check_edges(unit, ctx.tenant, history, marks)

        modes = []
        address = task.mode_decision
        while address:
            mode = await (await unit.repository(ModeDecision)).get(address)
            assert mode.task.id == task.id and mode not in modes
            modes.append(mode)
            address = mode.previous
        humans = [h for h in await (await unit.repository(HumanStep)).list() if h.run == run]
        assert all(h.task.id == task.id and h.state != "open" for h in humans)
        source = await (await unit.repository(RequestEnvelope)).get(task.request)
        prompt = await (await unit.repository(OriginalPrompt)).get(source.prompt)
        spec = await (await unit.repository(TaskSpecification)).get(task.specification)
        if expected != KIT:
            assert marks[0].outputs == ((source.prompt, prompt.digest),)
            assert marks[1].outputs == ((task.request, source.digest),)
            assert modes and modes[0].effective == task.effective_mode
            grants = await _check_spend(unit, task)
            if expected == ANALYSIS:
                assert all(g.dimension == "calls" and g.state == "settled" for g in grants)
                assert all((g.observed is None) == (g.basis == "unknown") for g in grants)
                assert sum(g.amount if g.observed is None else g.observed for g in grants) == 1
            if "RUN-16" in expected:
                assert await _receipts(unit, task) > 0
            if "RUN-15" in expected:
                assert [(h.kind, h.state) for h in humans] == [("approval", "answered")] * (
                    expected.count("RUN-15") - expected.count("RUN-16")
                )
            elif expected.count("RUN-11") == 2:
                assert [(h.kind, h.state) for h in humans] == [("clarification", "answered")]
            else:
                assert not humans
            (release,) = [m for m in marks if m.stage == "RUN-19"]
            assert release.outputs[1][0] == task.delivery
        # Compare semantic results across runs without comparing generated IDs or clocks.
        result = digest(
            {
                "prompt": prompt.digest,
                "specification": spec.digest,
                "states": [str(t.state) for t in history],
                "outcome": task.outcome,
                "status": operation.status,
                "stages": [(m.stage, m.outcome) for m in marks],
            }
        )
        return operation, task, tuple(modes), result
