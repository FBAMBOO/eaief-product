"""Review authority at transition time, including prior stages and preservation."""

import json
from dataclasses import asdict, replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from eaief import model as m
from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage.schema import audit_entries
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import Holds, Knowledge, KnowledgeRules
from eaief.services.knowledge.records import ref
from eaief.services.verification.certificates import certify
from tests.acceptance.test_context_lifecycle import build_s1
from tests.catalog.examples import Workshop, finding, witnesses
from tests.integration.test_knowledge_ordering import RULES, command, prepare, row
from tests.integration.test_knowledge_ordering import case as case
from tests.policy.examples import permit
from tests.requirements.examples import revise, source
from tests.workflow.examples import engine, intake, pipeline, rows

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]


async def audit(w, action):
    async with transaction(w.database.store, w.ctx, False) as unit:
        wires = await unit.scope.db.scalars(
            select(audit_entries.c.wire).filter_by(tenant=w.ctx.tenant)
        )
        return [
            r["details"] for r in map(json.loads, wires) if r["action"] == action + ".committed"
        ]


async def remove_roles(w, actor):
    await w.identity.assign_roles(
        w.request(), Ref("other_registered", actor.principal, 1, w.ctx.tenant), ()
    )


def ignored(actor, vote, decision="approve"):
    return {
        "reviewer": actor.principal,
        "review": asdict(vote),
        "decision": decision,
        "stage": "verified",
    }


async def check_transition(w, item, counted, disregarded):
    (change,) = [r for r in await rows(w, m.KnowledgeTransition) if r.item == ref(item)]
    assert set(change.reviews) == set(counted) and len(change.reviews) == len(counted)
    action = "knowledge.verify" if item.state == "verified" else "knowledge.accept"
    (record,) = [r for r in await audit(w, action) if r.get("item") == asdict(ref(item))]
    assert record["disregarded"] == disregarded
    assert await w.chain() > 0


@pytest.mark.case("current-approval")
@pytest.mark.parametrize("loss", ["none", "roles", "disabled", "policy"])
async def test_only_eligible_approvals_count(case, loss):
    w = case.w
    promoter, other = case.actors[:2]
    item = await case.propose()
    earlier = await case.vote(item, "verified", other)
    current = await case.vote(item, "verified", promoter)
    if loss == "roles":
        await remove_roles(w, other)
        with pytest.raises(PolicyDenied, match=r"^Caller is ineligible for verified[.]$"):
            await case.vote(item, "verified", other, "deny")
    elif loss == "disabled":
        await w.identity.set_enabled(
            w.request(), Ref("other_registered", other.principal, 1, w.ctx.tenant), False
        )
    elif loss == "policy":
        await w.install(
            permit("knowledge.*"),
            {
                "id": "withdraw",
                "action": "knowledge.review",
                "effect": "forbid",
                "when": [person(other)],
            },
        )
        with pytest.raises(PolicyDenied):
            await case.vote(item, "verified", other)
    result = await case.promote(item, 0)
    counted = [current, earlier] if loss == "none" else [current]
    await check_transition(w, result, counted, [] if loss == "none" else [ignored(other, earlier)])


@pytest.mark.case("replacement-quorum")
async def test_departed_vote_requires_a_replacement_at_quorum_two(case):
    w = case.w
    settings = RULES.model_dump(mode="json")
    settings["classes"][1]["verified"]["quorum"] = 2
    case.service = Knowledge(w.service, KnowledgeRules.model_validate_json(json.dumps(settings)))
    item = await case.propose()
    voter, former, third = case.actors[:3]
    old = await case.vote(item, "verified", former)
    first = await case.vote(item, "verified", voter)
    await remove_roles(w, former)
    cmd = case.promote_command(item, 0)
    for _ in range(2):
        with pytest.raises(PolicyDenied, match=r"^Review quorum not met at verified[.]$"):
            await case.service.execute(w.request(voter), cmd)
    (refused,) = [r for r in await audit(w, "knowledge.verify") if r.get("status") == "refused"]
    assert refused["disregarded"] == [ignored(former, old)]
    assert not any(t.current == "verified" for t in await rows(w, m.KnowledgeTransition))
    second = await case.vote(item, "verified", third)
    await check_transition(w, await case.promote(item, 0), [first, second], [ignored(former, old)])


@pytest.mark.case("current-denial")
@pytest.mark.parametrize("departed", [True, False])
async def test_latest_eligible_denial_only(case, departed):
    w = case.w
    voter, other = case.actors[:2]
    item = await case.propose()
    first = await case.vote(item, "verified", voter)
    await case.vote(item, "verified", other)
    denial = await case.vote(item, "verified", other, "deny")
    if departed:
        await remove_roles(w, other)
        counted, excluded = [first], [ignored(other, denial, "deny")]
    else:
        with pytest.raises(PolicyDenied, match=r"^Eligible denial stands at verified[.]$"):
            await case.promote(item, 0)
        counted, excluded = [first, await case.vote(item, "verified", other)], []
    await check_transition(w, await case.promote(item, 0), counted, excluded)


@pytest.mark.case("past-promoter")
@pytest.mark.parametrize("reserve", [True, False])
async def test_previous_promoter_can_depart_but_quorum_must_survive(case, reserve):
    w = case.w
    verifier, approver, third = case.actors[:3]
    item = await case.propose()
    vote = await case.vote(item, "verified", verifier)
    if reserve:
        backup = await case.vote(item, "verified", third)
    verified = await case.promote(item, 0)
    approval = await case.vote(verified, "accepted", approver)
    await remove_roles(w, verifier)
    if reserve:
        await check_transition(
            w, await case.promote(verified, 1), [backup, approval], [ignored(verifier, vote)]
        )
    else:
        with pytest.raises(PolicyDenied, match=r"^Review quorum not met at verified[.]$"):
            await case.promote(verified, 1)
        (refused,) = [r for r in await audit(w, "knowledge.accept") if r.get("status") == "refused"]
        assert refused["disregarded"] == [ignored(verifier, vote)]
        with pytest.raises(InvalidValue):
            await case.vote(verified, "verified", third)
        rejected = await case.service.execute(
            w.request(),
            command(w, w.ctx, m.RejectKnowledge, item=ref(verified), reason="Review again."),
        )
        assert (await row(w, m.KnowledgeItem, rejected)).state == "rejected"
        fresh = await case.propose()
        assert fresh.id != item.id
        await case.vote(fresh, "verified", third)
        assert (await replace(case, actors=(third,)).promote(fresh, 0)).state == "verified"


@pytest.mark.case("promoter-vote")
async def test_eligible_promoter_needs_own_approval(case):
    item = await case.propose()
    await case.vote(item, "verified", case.actors[1])
    with pytest.raises(
        PolicyDenied, match=r"^The promoter must have reviewed this destination[.]$"
    ):
        await case.promote(item, 0)
    await case.vote(item, "verified", case.actors[0])
    assert (await case.promote(item, 0)).state == "verified"


def person(actor):
    return {"attribute": "principal.id", "op": "equals", "value": actor.principal}


@pytest.mark.case("workflow-review")
async def test_recheck_has_no_continuation_attributes(case, monkeypatch):
    w = case.w
    verifier, approver, coordinator = case.actors[:3]
    item = await case.propose()
    await case.vote(item, "verified", verifier)
    verified = await case.promote(item, 0)
    await case.vote(verified, "accepted", approver)
    await w.install(permit("workflow.*"), permit("knowledge.*", id="govern"))
    local = engine(w, coordinator, pipeline([]))
    run = (await local.start(approver, await intake(w, approver), "count")).run
    lease = await local.acquire(run, "worker")
    (position,) = await rows(w, m.WorkflowRun)
    ctx = await local.access.requester(run, lease, position, w.service.ids.new("req"))
    seen = {}
    decide = BuiltinEngine.decide

    async def observe(self, caller, request):
        if request.action.startswith("knowledge."):
            seen[request.action, caller.principal] = dict(caller.attributes)
        return await decide(self, caller, request)

    monkeypatch.setattr(BuiltinEngine, "decide", observe)
    result = await case.service.execute(ctx, case.promote_command(verified, 1))
    assert (await row(w, m.KnowledgeItem, result)).state == "accepted"
    assert seen["knowledge.accept", approver.principal]["workflow_run"] == run.id
    assert seen["knowledge.review", verifier.principal] == {"principal_kind": "human"}
    assert seen["knowledge.review", approver.principal] == {"principal_kind": "human"}
    assert any(
        r.get("workflow_coordinator") == coordinator.principal
        for r in await audit(w, "knowledge.accept")
    )


@pytest.mark.case("restrictive-knowledge-policy")
async def test_restrictive_policy_at_each_boundary(case):
    w = case.w
    allowed, blocked = case.actors[:2]
    actions = ("knowledge.*", "hold.place", "hold.inspect", "hold.release", "source.delete")
    await w.install(
        *(
            permit(action, id="allow-" + str(i), when=[person(allowed)])
            for i, action in enumerate(actions)
        )
    )
    holds = Holds(w.service)
    for actor in (blocked, allowed):
        proposal = command(
            w, actor, m.ProposeKnowledge, claim=case.claim, evidence=(case.evidence,)
        )
        place = command(w, actor, m.PlaceHold, target=case.obj, reason="Preserve.")
        if actor == blocked:
            with pytest.raises(PolicyDenied):
                await case.service.execute(w.request(actor), proposal)
            with pytest.raises(PolicyDenied):
                await holds.place(w.request(actor), place)
        else:
            key = await case.service.execute(w.request(actor), proposal)
            assert (await row(w, m.KnowledgeItem, key)).state == "candidate"
            held = await holds.place(w.request(actor), place)
    with pytest.raises(PolicyDenied):
        await holds.inspect(w.request(blocked), held)
    assert (await holds.inspect(w.request(allowed), held)).records
    for actor in (blocked, allowed):
        release = command(w, actor, m.ReleaseHold, hold=held, reason="Done.")
        if actor == blocked:
            with pytest.raises(PolicyDenied):
                await holds.release(w.request(actor), release)
        else:
            await holds.release(w.request(actor), release)
    for actor in (blocked, allowed):
        delete = command(w, actor, m.DeleteSourceObject, target=case.obj, reason="Withdraw.")
        if actor == blocked:
            with pytest.raises(PolicyDenied):
                await holds.delete_source(w.request(actor), delete)
        else:
            await holds.delete_source(w.request(actor), delete)
    decisions = await rows(w, m.PolicyDecision)
    for action in ("knowledge.propose", *actions[1:]):
        assert {(r.principal, r.effect) for r in decisions if r.action == action} == {
            (blocked.principal, "deny"),
            (allowed.principal, "permit"),
        }


@pytest.mark.case("hold-maintenance")
async def test_only_maintenance_expires_holds(case):
    w = case.w
    holds = Holds(w.service, maintenance=w.ctx.principal)
    key = await holds.place(
        w.request(),
        command(
            w,
            w.ctx,
            m.PlaceHold,
            target=case.obj,
            reason="Preserve.",
            expires_at=w.database.clock.now() + timedelta(seconds=1),
        ),
    )
    w.database.clock.advance(timedelta(seconds=1))
    with pytest.raises(PolicyDenied, match="maintenance principal"):
        await holds.expire(w.request(case.actors[0]), w.tenant, 10)
    assert await holds.expire(w.request(), w.tenant, 10) == 1
    assert await holds.expire(w.request(), w.tenant, 10) == 0
    assert (await row(w, m.Hold, replace(key, revision=2))).released_by == w.ctx.principal


@pytest.mark.case("knowledge-other-tenant")
async def test_foreign_reference_fails_even_for_same_identifier(case):
    w = case.w
    item = await case.propose()
    async with transaction(w.database.store, w.ctx, False) as unit:
        data = await knowledge_data(unit)
        with pytest.raises(MissingRecord):
            await data.dependants(replace(case.obj, tenant=w.service.ids.new("ten")))
        assert await data.dependants(case.obj) == (ref(item),)


@pytest.mark.case("certificate-premises")
async def test_forged_premises_alone_are_refused(case):
    w = case.w
    item = await case.propose()
    async with transaction(w.database.store, w.ctx) as unit:
        claim = await (await unit.repository(m.Claim)).get(case.claim)
        certs = [
            await certify(
                unit,
                w.service,
                w.ctx,
                RULES.classes[0].profile,
                m.JsonObject({}),
                premises,
                (),
                case.assessment,
                m.JsonObject({"claim": claim.model_dump(mode="json")}),
            )
            for premises in ((case.claim,), (case.evidence,), (case.claim, case.evidence))
        ]
    for forged in certs[:-1]:
        with pytest.raises(InvalidValue, match="Certificate"):
            await case.vote(item, "verified", case.actors[0], proofs=(forged,))
    await case.vote(item, "verified", case.actors[0], proofs=(certs[-1],))
    assert (await case.promote(item, 0)).state == "verified"


@pytest.mark.case("every-record-carries-every-subject")
async def test_each_cited_record_carries_every_subject_of_the_claim(world):
    """244.5 as read in 313.6. A claim about a pair cites two records and one of them lacks a
    subject: refused at the proposal, although the other carries both. Nothing is stored.
    Control: with two records that carry the pair, the same claim becomes active knowledge."""
    w = world
    workshop = await Workshop(w).install()
    pair = ("flue", "kiln")
    records = {"both": finding(pair), "again": finding(pair), "half": finding(("kiln",))}
    await source(workshop, records, pair)
    workshop.later()
    found = {e.locator: (e, key) for e, key in await witnesses(w)}
    both, again, half = (found[name + ".json"] for name in records)
    assert (both[0].subjects, half[0].subjects) == (pair, ("kiln",))
    case = await prepare(w, *both)

    async def cite(*cited):
        """The pair's claim and its supported assessment, resting on these records."""
        keys = tuple(key for _, key in cited)
        cites = [asdict(key) for key in keys]
        async with transaction(w.database.store, w.ctx) as unit:
            claims = await unit.repository(m.Claim)
            checks = await unit.repository(m.ClaimAssessment)
            new = w.service.ids.new
            claim = revise(await claims.get(case.claim), id=new("clm"), citations=cites)
            fields = {"claim": asdict(ref(claim)), "witnesses": cites}
            check = revise(await checks.get(case.assessment), id=new("asm"), **fields)
            await claims.append(claim, 0)
            await checks.append(check, 0)
        proposal = command(
            w,
            w.ctx,
            m.ProposeKnowledge,
            claim=ref(claim),
            evidence=keys,
            series="inspection",
            knowledge_class="high_risk",
        )
        return replace(case, claim=ref(claim), assessment=ref(check)), proposal

    _, proposal = await cite(both, half)
    with pytest.raises(InvalidValue, match=r"^Support must match the cited evidence[.]$"):
        await case.service.execute(w.request(), proposal)
    assert not await rows(w, m.KnowledgeItem)
    supported, proposal = await cite(both, again)
    item = await row(w, m.KnowledgeItem, await case.service.execute(w.request(), proposal))
    for index, stage in enumerate(("verified", "accepted", "active")):
        await supported.vote(item, stage, case.actors[index])
        item = await supported.promote(item, index)
    assert item.state == "active" and set(item.evidence) == {both[1], again[1]}


@pytest.mark.case("last-covering-hold")
async def test_last_release_removes_preserved_segments_once(world, tmp_path, monkeypatch):
    w = world
    scenario = await build_s1(w, tmp_path, monkeypatch)
    target = next(i.object_ref for i in scenario.package.items if i.text == scenario.manual)
    holds = Holds(w.service)
    left, right = [
        await holds.place(
            w.request(), command(w, w.ctx, m.PlaceHold, target=target, reason="Preserve.")
        )
        for _ in range(2)
    ]
    scenario.path.unlink()
    await scenario.catalog.ingest(scenario.source)
    body = (scenario.manual.encode(),)
    assert (await holds.inspect(w.request(), left)).segments == body
    for key, expected in ((left, body), (right, ())):
        release = command(w, w.ctx, m.ReleaseHold, hold=key, reason="Done.")
        result = await holds.release(w.request(), release)
        assert await holds.release(w.request(), release) == result
        async with transaction(w.database.store, w.ctx, False) as unit:
            assert await (await knowledge_data(unit)).preserved(target) == expected
        if key == left:
            assert (await holds.inspect(w.request(), right)).segments == body
        with pytest.raises(MissingRecord):
            await holds.inspect(w.request(), key)
    counts = {
        r["ended"]["id"]: r["segments_removed"]
        for r in await audit(w, "hold.release")
        if "ended" in r
    }
    assert counts == {left.id: 0, right.id: 1}
    assert await w.chain() > 0


@pytest.mark.case("unavailable-support")
async def test_lost_support_is_refused_as_missing_not_as_quorum(case):
    w = case.w
    item = await case.ready()
    await Holds(w.service).delete_source(
        w.request(),
        command(w, w.ctx, m.DeleteSourceObject, target=case.obj, reason="Source removed."),
    )
    # Unavailable support is the refusal; no earlier vote is reported as disregarded for it.
    with pytest.raises(MissingRecord, match=r"^Evidence is no longer available[.]$"):
        await case.promote(item, 2, replaces=None)
    assert [r for r in await audit(w, "knowledge.publish") if r.get("disregarded")] == []
