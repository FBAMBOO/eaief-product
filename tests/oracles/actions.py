"""S4 independent accounting. Read the external ledger and exact stored revisions."""

import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import asdict

from sqlalchemy import select

from eaief.adapters.storage.schema import audit_entries
from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.model import (
    ActionIntent,
    Approval,
    ApprovalRequest,
    Capability,
    Evidence,
    Execution,
    Plan,
    PolicyAuditRecord,
    PolicyDecision,
    Receipt,
    Task,
)
from eaief.ports import transaction
from eaief.ports.action_storage import action_data

METRICS = ("effect_keys", "approval_required", "verified", "attempts", "compensations")
FIELDS = {
    "tenant",
    "task",
    "plan",
    "step",
    "capability",
    "target",
    "parameters",
    "expected_effect",
    "idempotency_key",
}


def require_coverage(counts):
    for name in METRICS:
        assert counts[name] > 0, f"Empty S4 denominator: {name}"


def external(path):
    with closing(sqlite3.connect(path)) as db:
        calls = db.execute(
            "SELECT phase, execution, action_key, fence, target FROM calls ORDER BY rowid"
        ).fetchall()
        effects = db.execute(
            "SELECT execution, action_key, observed, target FROM effects"
        ).fetchall()
    assert len({key for _, key, _, _ in effects}) == len(effects), "duplicate effect"
    assert len({exe for exe, _, _, _ in effects}) == len(effects), "multiple effects per execution"
    return calls, effects


def effect_count(path, identifier):
    return sum(exe == identifier for exe, *_ in external(path)[1])


def identity(record, link):
    assert (record.id, record.tenant, record.revision) == (link.id, link.tenant, link.revision)


async def trace(unit, row, required, calls, effects, receipts, counts, audits):
    async def get(kind, ref):
        item = await (await unit.repository(kind)).get(ref)
        identity(item, ref)
        assert ref.tenant == row.tenant
        return item

    intent = await get(ActionIntent, row.intent)
    assert intent.action_digest == digest(intent.model_dump(mode="json", include=FIELDS))
    assert row.idempotency_key == intent.idempotency_key and row.plan == intent.plan
    task = await get(Task, intent.task)
    plan = await get(Plan, intent.plan)
    identity(task, plan.task)
    (step,) = [step for step in plan.steps if step.key == intent.step]
    cap = await get(Capability, step.capability)
    identity(cap, intent.capability)
    decision = await get(PolicyDecision, row.decision)
    assert decision.action == "tool.submit" and decision.resource == row.intent
    assert bool(decision.obligations) == required and decision.effect != "deny"
    records = await (await unit.repository(Execution)).history(row.id)
    assert records[-1] == row
    data = await action_data(unit)
    points = []
    for revision, version in enumerate(records, 1):
        journal = await data.get("execution-journal", row.id, revision)
        assert journal and journal.sequence == version.revision == revision
        identity(version, journal.target)
        detail = journal.document.unpack()
        assert detail["fence"] == version.fence and detail["at"] == version.created_at.isoformat()
        key = detail["decision"], journal.document
        assert audits[key] > 0, (
            "missing committed audit",
            detail,
            [a.unpack() for address, a in audits if address == key[0]],
        )
        audits[key] -= 1
        points.append(detail["point"])
    for phase, exe, key, fence, target in calls:
        if exe != row.id:
            continue
        assert key == row.idempotency_key and target == intent.target.id
        indices = [
            i
            for i, p in enumerate(points)
            if p == phase + "_authorized" and records[i].fence == fence
        ]
        assert indices and phase + "_observed" in points[indices[0] + 1 :]
        assert records[indices[0]].created_at <= row.created_at
        counts["attempts"] += 1
    own = [effect for effect in effects if effect[0] == row.id]
    if own:
        assert own[0][1] == intent.idempotency_key and own[0][3] == intent.target.id
        assert any(
            exe == row.id and phase in ("submit", "compensate", "replay")
            for phase, exe, *_ in calls
        )
        counts["effect_keys"] += 1
    if required and own:
        counts["approval_required"] += 1
        assert row.approvals
        used = records[points.index("submit_authorized")]
        assert used.approvals == row.approvals
        people = set()
        requests = set()
        for ref in row.approvals:
            vote = await get(Approval, ref)
            original = await get(ApprovalRequest, vote.request)
            history = await (await unit.repository(ApprovalRequest)).history(original.id)
            request = history[-1]
            requests.add(request.id)
            assert request.state == "consumed" and vote.state == "consumed"
            assert request.binding == vote.binding == original.binding
            assert (
                vote.binding.intent_digest == intent.action_digest
                and vote.binding.plan == intent.plan
            )
            assert request.requester == decision.principal == intent.created_by
            assert vote.approver in request.approvers and vote.approver != request.requester
            assert vote.created_at <= used.created_at < request.expires_at
            before = await get(Approval, Ref("approval", vote.id, vote.revision - 1, vote.tenant))
            assert before.state == "approved" and before.approver == vote.approver
            assert before.binding == vote.binding and before.request == vote.request
            bound = await get(PolicyDecision, request.binding.policy_decision)
            for attr in ("principal", "action", "resource", "effect", "rules", "obligations"):
                assert getattr(bound, attr) == getattr(decision, attr)
            people.add(vote.approver)
        assert len(requests) == 1 and len(people) == len(row.approvals) >= request.quorum
    if not required:
        assert not row.approvals
    observed = [r for r in receipts if r.execution.id == row.id]
    for idx, receipt in enumerate(observed, 1):
        authorized = await get(Execution, receipt.execution)
        assert (
            authorized.intent == row.intent
            and points[authorized.revision - 1] == "readback_authorized"
        )
        assert authorized.decision == row.decision and authorized.approvals == row.approvals
        assert receipt.evidence and receipt.expected_effect == intent.expected_effect
        for evidence in receipt.evidence:
            await get(Evidence, evidence)
        link = await data.get("execution-receipt", row.id, idx)
        identity(receipt, link.target)
        obs = await data.get("execution-journal", row.id, authorized.revision + 1)
        assert obs.document.unpack()["detail"]["receipt"] == asdict(link.target)
        if receipt.comparison == "match":
            assert own and receipt.effect_digest == intent.expected_effect == own[0][2]
        elif receipt.comparison == "different":
            assert receipt.effect_digest != intent.expected_effect
        else:
            assert receipt.comparison == "absent" and not own
    if row.state == "verified":
        counts["verified"] += 1
        assert observed and observed[-1].comparison == "match"
    if row.compensates:
        counts["compensations"] += 1
        parent = await get(Execution, row.compensates)
        assert any(
            r.execution.id == parent.id and r.comparison in ("match", "different") for r in receipts
        )
        assert parent.idempotency_key != row.idempotency_key
        child = await data.latest("execution-compensation", parent.id)
        assert child.target.id == row.id
    return [r.comparison for r in observed]


async def assess(store, ctx, path, expected, original):
    calls, effects = external(path)
    counts = Counter()
    async with transaction(store, ctx, write=False) as unit:
        assert await (await unit.audit()).verify() > 0
        audits = Counter()
        query = select(audit_entries.c.wire).where(audit_entries.c.tenant == ctx.tenant)
        for wire in (await unit.scope.db.execute(query)).scalars():
            if json.loads(wire).get("outcome") == "committed":
                entry = PolicyAuditRecord.model_validate_json(wire)
                if "point" in entry.details.unpack():
                    audits[entry.decision.id, entry.details] += 1
        rows = await (await unit.repository(Execution)).list()
        receipts = await (await unit.repository(Receipt)).list()
        ids = {row.id for row in rows}
        assert {c[1] for c in calls} | {e[0] for e in effects} | {
            r.execution.id for r in receipts
        } <= ids
        assert original in ids
        assert all(
            r.id == original
            or r.compensates
            or (r.state == "queued" and not any(c[1] == r.id for c in calls))
            for r in rows
        )
        rows = [r for r in rows if r.id == original or r.compensates]
        assert len(rows) == 1 + int(expected["child"] is not None)
        for row in rows:
            key = expected if row.id == original else expected["child"]
            assert row.state == key["state"] and effect_count(path, row.id) == key["effects"]
            result = await trace(
                unit, row, expected["approval"], calls, effects, receipts, counts, audits
            )
            assert result == key["receipts"]
    return counts
