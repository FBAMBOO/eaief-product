"""Exercise the generated S4 scripts and check the independent chain on each store."""

import asyncio
import hashlib
import json
from collections import Counter
from dataclasses import asdict, replace
from datetime import timedelta
from pathlib import Path

import pytest

from eaief.kernel.errors import InvalidValue
from eaief.model import JsonObject, RequestCompensation, RevokeApproval
from eaief.services.execution.journal import Point, execution_ref
from eaief.services.policy.risk import SubmissionRisk
from tests.integration.test_execution_recovery import reconcile, restart
from tests.oracles.actions import METRICS, assess, require_coverage
from tests.policy.examples import make_world, permit
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed

ROOT = Path(__file__).resolve().parents[2] / "datasets" / "s4-actions"
CASES = json.loads((ROOT / "cases.json").read_bytes())
KEY = json.loads((ROOT / "answer-key.json").read_bytes())
pytestmark = [pytest.mark.acceptance, pytest.mark.ac("WP12-A9", "WP12-A10"), pytest.mark.case("S4")]


def test_generated_action_manifest_and_denominators():
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    registry = json.loads((ROOT.parent / "reference-digests.json").read_bytes())
    assert hashlib.sha256((ROOT / "manifest.json").read_bytes()).hexdigest() == registry["S4"]
    for name, address in manifest["files"].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == address
    assert {item["id"] for item in CASES} == set(KEY) and len(KEY) == len(CASES)
    for key in METRICS:
        with pytest.raises(AssertionError, match=key):
            require_coverage(Counter({k: int(k != key) for k in METRICS}))


class Crash(BaseException):
    pass


async def run_case(world, path, item):
    expected = KEY[item["id"]]
    s = await scenario(
        world,
        path,
        action=item,
        approval=item["approval"],
        idempotent=item["idempotent"],
        effect="irreversible_write" if item["irreversible"] else "reversible_write",
    )
    step = item["stop"]
    clock = world.database.clock
    if step == "expiry at decision":
        clock.advance(timedelta(seconds=3600))
    votes = []
    for person in item["votes"]:
        if person == "requester" or step == "expiry at decision":
            with pytest.raises(
                InvalidValue, match="eligible" if person == "requester" else "expired"
            ):
                await s.cast_vote(world.ctx if person == "requester" else s.people[0])
        elif person == "reject":
            votes.append(await s.cast_vote(s.people[1], "rejected"))
        else:
            votes.append(await s.cast_vote(s.people[("Lee", "Robin", "Sam").index(person)]))

    async def revoke():
        await s.broker.approvals.revoke(
            world.request(),
            s.case.command(RevokeApproval, approval=votes[0], reason="Withdraw authority"),
        )

    if step == "revoke":
        await revoke()
    elif step == "expiry at submission":
        clock.advance(timedelta(seconds=3600))
    elif step == "successor":
        await s.case.planning.propose(
            world.request(),
            s.case.proposed(changed(s.case.plan, revision=2, previous=asdict(s.intent.plan))),
        )
    elif step == "policy":
        await world.install(
            *s.rules[:-1],
            s.rules[-1] | {"id": "replacement"},
            destinations={s.route.destination.id: "internal"},
        )
    elif step == "deny":
        await world.install(
            permit("*"),
            {"id": "closed", "action": "tool.submit", "effect": "forbid"},
            destinations={s.route.destination.id: "internal"},
        )
    elif step == "egress":
        await world.install(*s.rules, destinations={s.route.destination.id: "public"})
    elif step == "budget":
        s.broker.routes[s.case.cap, s.intent.target] = replace(
            s.route, charge=type(s.route.charge)(dimension="calls", value=101, unit="calls")
        )
    elif step == "descriptor":
        tool = s.case.registry.tool(s.case.ref("adapter", s.case.manifest))
        tool.capability = changed(tool.capability, effect="none")
    fault = item["fault"]
    phase = "readback" if fault in ("stale", "unavailable") else "submit"
    s.instrument.script[s.intent.idempotency_key, phase] = fault
    if step == "parameter":
        other = changed(
            s.intent,
            id=s.case.ex.ids.new("act"),
            idempotency_key="new parameters",
            parameters=JsonObject(
                s.intent.parameters.unpack() | {"reading": item["reading"] + 1}
            ).unpack(),
        )
        row = await s.broker.request(world.request(), s.case.execution(other), s.request)
    elif step == "crash":

        def stop(point):
            if point == Point.SUBMIT_OBSERVED:
                raise Crash()

        s.broker.after_commit = stop
        with pytest.raises(Crash):
            await s.submit()
        clock.advance(timedelta(seconds=61))
        row = await restart(s).reconcile(world.request(), reconcile(s, s.queued))
    elif step == "duplicates":
        results = await asyncio.gather(
            *(
                restart(s).submit(world.request(), execution_ref(s.queued), s.request)
                for _ in range(3)
            )
        )
        assert {r.id for r in results} == {s.queued.id}
        row = await s.broker.read(world.request(), execution_ref(s.queued))
    else:
        row = await s.submit()
    if step == "late revoke":
        await revoke()
    if fault in (
        "no_answer",
        "reset_before",
        "reset_after",
        "server_error",
        "lost_reply",
        "delayed",
    ):
        assert row.state == "unknown_effect"
        clock.advance(timedelta(seconds=61))
        row = await restart(s).reconcile(world.request(), reconcile(s, row))
        assert s.instrument.calls(row.id).count(("submit",)) == 1
    if item["compensation"]:
        child = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="restore")
        if item["compensation"] == "uncertain":
            s.instrument.script[child.idempotency_key, "compensate"] = "lost_reply"
        cmd = s.case.command(
            RequestCompensation,
            execution=execution_ref(row),
            compensation=child,
            reason="Restore the earlier value",
        )
        await s.broker.compensation(world.request(), cmd)
    assert (
        await s.broker.disposition(world.request(), execution_ref(row)) == expected["disposition"]
    )
    return await assess(world.database.store, world.ctx, path, expected, row.id)


@pytest.mark.anyio
@pytest.mark.parametrize("item", CASES, ids=lambda item: item["id"])
async def test_actions_and_receipt_lineage(world, tmp_path, item, monkeypatch, record_property):
    risks = []
    original = SubmissionRisk.evaluate

    def capture(self, lattice):
        result = original(self, lattice)
        risks.append(result[0].unpack()["risk"])
        return result

    monkeypatch.setattr(SubmissionRisk, "evaluate", capture)
    counts = await run_case(world, tmp_path / "ledger", item)
    assert set(risks) == {KEY[item["id"]]["risk"]}
    for name in METRICS:
        record_property(name, counts[name])


@pytest.mark.anyio
async def test_live_oracle_denominators(world, tmp_path):
    counts = Counter()
    for item in CASES:
        if item["id"] in ("approved", "completed correction"):
            counts.update(
                await run_case(await make_world(world.database), tmp_path / item["id"], item)
            )
    require_coverage(counts)


@pytest.mark.anyio
async def test_each_receipt_link_must_resolve(world, tmp_path, monkeypatch):
    """Withhold one read at a time without editing any immutable production row."""
    import sqlite3
    from contextlib import closing

    from eaief.adapters.storage.actions import SQLActionData
    from eaief.adapters.storage.records import RevisionRepository
    from eaief.kernel.errors import MissingRecord
    from eaief.model import (
        ActionIntent,
        Approval,
        ApprovalRequest,
        Capability,
        Evidence,
        Execution,
        Plan,
        PolicyDecision,
        Receipt,
        Task,
    )

    path = tmp_path / "chain"
    s = await scenario(world, path)
    for person in s.people[:2]:
        await s.cast_vote(person)
    result = await s.submit()
    args = (world.database.store, world.ctx, path, KEY["approved"], result.id)
    assert (await assess(*args))["verified"] == 1
    get = RevisionRepository.get
    for kind in (
        ActionIntent,
        Approval,
        ApprovalRequest,
        Capability,
        Evidence,
        Execution,
        Plan,
        PolicyDecision,
        Task,
    ):

        async def without_link(repo, ref, kind=kind):
            if repo.model is kind:
                raise MissingRecord("Synthetic missing link.")
            return await get(repo, ref)

        with monkeypatch.context() as patch:
            patch.setattr(RevisionRepository, "get", without_link)
            with pytest.raises(MissingRecord, match="missing link"):
                await assess(*args)

    read = RevisionRepository.list

    async def without_receipt(repo):
        return () if repo.model is Receipt else await read(repo)

    with monkeypatch.context() as patch:
        patch.setattr(RevisionRepository, "list", without_receipt)
        with pytest.raises(AssertionError):
            await assess(*args)

    link = SQLActionData.get

    async def without_journal(data, relation, owner, sequence):
        if relation == "execution-journal":
            return None
        return await link(data, relation, owner, sequence)

    with monkeypatch.context() as patch:
        patch.setattr(SQLActionData, "get", without_journal)
        with pytest.raises(AssertionError):
            await assess(*args)
    assert (await assess(*args))["verified"] == 1
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO effects SELECT * FROM effects")
    with pytest.raises(AssertionError, match="duplicate effect"):
        await assess(*args)
