"""Authenticated human votes, competing publications, withdrawal and preservation."""

import contextlib
import json
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from eaief import model as m
from eaief.adapters.storage.schema import audit_entries, outbox
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import (
    Holds,
    Knowledge,
    KnowledgeRules,
    KnowledgeUse,
    Propagation,
)
from eaief.services.knowledge.records import ref
from tests.catalog.examples import Workshop, finding, witnesses
from tests.requirements.examples import meta, revise, source

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]
RULES = KnowledgeRules.model_validate_json(
    (Path(__file__).parents[2] / "docs/development/knowledge-policy.json").read_bytes()
)


def command(w, actor, cls, **kw):
    return cls(
        **(meta(w, "cmd") | {"created_by": actor.principal}),
        idempotency_key=w.service.ids.new("req"),
        **kw,
    )


async def row(w, cls, key):
    async with transaction(w.database.store, w.ctx, False) as unit:
        return await (await unit.repository(cls)).get(key)


@dataclass
class Case:
    w: object
    service: Knowledge
    profile: Ref
    claim: Ref
    evidence: Ref
    obj: Ref
    assessment: Ref
    actors: tuple

    async def propose(self, series="inspection", **kw):
        w = self.w
        cmd = command(
            w,
            w.ctx,
            m.ProposeKnowledge,
            claim=self.claim,
            evidence=(self.evidence,),
            series=series,
            knowledge_class="high_risk",
            **kw,
        )
        ctx = w.request()
        result = await self.service.execute(ctx, cmd)
        assert result == await self.service.execute(ctx, cmd)
        with pytest.raises(StorageConflict):
            await self.service.execute(ctx, revise(cmd, series="another"))
        return await row(w, m.KnowledgeItem, result)

    async def vote(self, item, stage, actor, decision="approve", proofs=None):
        refs = (self.assessment,) if stage == "verified" else ()
        return await self.service.execute(
            self.w.request(actor),
            command(
                self.w,
                actor,
                m.RecordKnowledgeReview,
                item=ref(item),
                content_digest=item.content_digest,
                destination=m.KnowledgeState(stage),
                proofs=refs if proofs is None else proofs,
                decision=decision,
            ),
        )

    def promote_command(self, item, index, **kw):
        actor = self.actors[index]
        cls = (m.VerifyKnowledge, m.AcceptKnowledge, m.PublishKnowledge)[index]
        args = (
            {"profile": self.profile}
            if index == 0
            else {"content_digest": item.content_digest, "reason": "Review completed."}
        )
        return command(self.w, actor, cls, item=ref(item), **(args | kw))

    async def promote(self, item, index, **kw):
        actor = self.actors[index]
        result = await self.service.execute(
            self.w.request(actor), self.promote_command(item, index, **kw)
        )
        new = await row(self.w, m.KnowledgeItem, result)
        assert new.content_digest == item.content_digest and new.digest != item.digest
        return new

    async def ready(self, series="inspection"):
        item = await self.propose(series)
        for index, stage in enumerate(("verified", "accepted", "active")):
            await self.vote(item, stage, self.actors[index])
            if index < 2:
                item = await self.promote(item, index)
        return item


@pytest.fixture
async def case(world):
    w = world
    workshop = await Workshop(w).install()
    await source(workshop, {"inspection": finding()}, ("kiln",))
    workshop.later()
    [(evidence, key)] = await witnesses(w)
    return await prepare(w, evidence, key)


async def prepare(w, evidence, key):
    """Register the reviewers, claim, assessment and procedure for knowledge on one witness."""
    actors = []
    for role in ("reviewer", "publisher"):
        await w.identity.set_role(w.request(), w.tenant, role, True)
    for name in ("Verifier", "Approver", "Publisher", "Agent"):
        principal = w.target("other_registered", "pri")
        await w.identity.create_principal(
            w.request(),
            principal,
            name,
            ("reviewer", "publisher"),
            m.JsonObject({"principal_kind": "agent" if name == "Agent" else "human"}),
        )
        actors.append(await w.authenticate((await w.issue_key(w.request(), principal)).take()))
    claim = m.Claim(
        **meta(w, "clm"),
        subjects=evidence.subjects,
        predicate=evidence.predicate,
        conclusion=evidence.conclusion,
        citations=(key,),
        material=True,
        epistemic_status=EpistemicStatus.OBSERVED,
        lifecycle_status=LifecycleStatus.RAW,
    )
    assessment = m.ClaimAssessment(
        **meta(w, "asm"),
        claim=ref(claim),
        witnesses=(key,),
        identity_matches=True,
        authoritative=True,
        final_in_force=True,
        conclusion_supported=True,
        competing_evidence=(),
        outcome="supported",
    )
    profile = m.VerificationProcedure(
        **meta(w, "prc"), method=RULES.classes[0].profile, parameters=m.JsonObject({})
    )
    async with transaction(w.database.store, w.ctx) as unit:
        for record in (claim, assessment, profile):
            await (await unit.repository(type(record))).append(record, 0)
    return Case(
        w,
        Knowledge(w.service, RULES),
        ref(profile),
        ref(claim),
        key,
        evidence.object_ref,
        ref(assessment),
        tuple(actors),
    )


@pytest.mark.case("knowledge-eligibility")
async def test_each_promotion_revisits_proofs_and_people(case):
    w = case.w
    verifier, approver, publisher, agent = case.actors
    item = await case.propose()
    with pytest.raises(PolicyDenied):
        await case.promote(item, 0)
    for actor in (w.ctx, agent):
        with pytest.raises(PolicyDenied):
            await case.vote(item, "verified", actor)
    with pytest.raises(InvalidValue):
        await case.vote(item, "verified", verifier, proofs=())
    with pytest.raises(MissingRecord):
        await case.vote(item, "verified", verifier, proofs=(w.target("other_registered", "asm"),))
    await case.vote(item, "verified", verifier, "deny")
    with pytest.raises(PolicyDenied):
        await case.promote(item, 0)
    await case.vote(item, "verified", verifier)
    verified = await case.promote(item, 0)
    with pytest.raises(StorageConflict):
        await case.promote(item, 0)
    with pytest.raises(PolicyDenied):
        await case.vote(verified, "accepted", verifier)
    await case.vote(verified, "accepted", approver)
    with pytest.raises(StorageConflict):
        await case.promote(verified, 1, content_digest=verified.digest)
    accepted = await case.promote(verified, 1)
    for actor in (verifier, approver):
        with pytest.raises(PolicyDenied):
            await case.vote(accepted, "active", actor)
    await case.vote(accepted, "active", publisher)
    with pytest.raises(StorageConflict):
        await case.promote(accepted, 2, content_digest=accepted.digest)
    await w.identity.assign_roles(
        w.request(), Ref("other_registered", verifier.principal, 1, w.ctx.tenant), ()
    )
    with pytest.raises(PolicyDenied):
        await case.promote(accepted, 2)
    cmd = command(w, w.ctx, m.RevokeKnowledge, item=ref(accepted), reason="Withdraw the finding.")
    result = await case.service.execute(w.request(), cmd)
    assert (await row(w, m.KnowledgeItem, result)).state == "revoked"
    assert await w.chain() > 0


@pytest.mark.case("knowledge-slot")
async def test_publication_compares_slot_and_commits_both_moves(case):
    w = case.w
    first = await case.ready()
    with pytest.raises(StorageConflict):
        await case.promote(first, 2, replaces=ref(first))
    active = await case.promote(first, 2)
    candidate = await case.ready()
    for prior in (None, ref(first)):
        with pytest.raises(StorageConflict):
            await case.promote(candidate, 2, replaces=prior)
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert await (await knowledge_data(unit)).active(active.scope, active.series) == ref(active)
    successor = await case.promote(candidate, 2, replaces=ref(active))
    async with transaction(w.database.store, w.ctx, False) as unit:
        data = await knowledge_data(unit)
        assert await data.active(active.scope, active.series) == ref(successor)
        assert ref(successor) in await data.dependants(case.evidence)
        assert ref(successor) in await data.dependants(case.obj)
        previous = await (await unit.repository(m.KnowledgeItem)).history(active.id)
        assert [r.state.value for r in previous] == [
            "raw",
            "candidate",
            "verified",
            "accepted",
            "active",
            "superseded",
        ]
        notices = await (await unit.repository(m.InvalidationNotice)).list()
        assert [r.cause for r in notices] == [ref(active)]
        moves = await (await unit.repository(m.KnowledgeTransition)).list()
        assert len(moves) == 9
        events = [
            json.loads(raw)["type"]
            for raw in await unit.scope.db.scalars(
                select(outbox.c.wire).filter_by(tenant=w.ctx.tenant)
            )
        ]
        assert sorted(e for e in events if e.startswith("eaief.knowledge.")) == sorted(
            f"eaief.knowledge.{r.previous.value}_to_{r.current.value}.v1" for r in moves
        )
    assert await w.chain() > 0


@pytest.mark.case("knowledge-held-revocation")
async def test_overlapping_holds_preserve_support_and_do_not_stop_revocation(case):
    w = case.w
    holds = Holds(w.service)
    active = await case.promote(await case.ready(), 2)

    async def place():
        cmd = command(
            w, w.ctx, m.PlaceHold, target=ref(active), reason="Keep the inspection record."
        )
        ctx = w.request()
        result = await holds.place(ctx, cmd)
        assert result == await holds.place(ctx, cmd)
        return result

    left, right = await place(), await place()
    with pytest.raises(StorageConflict, match="legal hold"):
        await case.service.execute(
            w.request(), command(w, w.ctx, m.DeleteKnowledge, item=ref(active), reason="Remove.")
        )
    cmd = command(w, w.ctx, m.RevokeKnowledge, item=ref(active), reason="Withdraw.")
    withdrawn = await case.service.execute(w.request(), cmd)
    assert (await row(w, m.KnowledgeItem, withdrawn)).state == "revoked"
    assert {ref(r) for r in (await holds.inspect(w.request(), left)).records} == {
        ref(active),
        case.claim,
        case.obj,
        case.evidence,
    }
    for hold in (left, right):
        delete = command(
            w, w.ctx, m.DeleteSourceObject, target=case.obj, reason="Remove the source."
        )
        with pytest.raises(StorageConflict, match="legal hold"):
            await holds.delete_source(w.request(), delete)
        release = command(w, w.ctx, m.ReleaseHold, hold=hold, reason="Inspection complete.")
        ctx = w.request()
        released = await holds.release(ctx, release)
        assert await holds.release(ctx, release) == released
        assert (await row(w, m.Hold, released)).released_by == ctx.principal
        with pytest.raises(MissingRecord):
            await holds.inspect(w.request(), hold)
    await holds.delete_source(
        w.request(),
        command(w, w.ctx, m.DeleteSourceObject, target=case.obj, reason="Remove the source."),
    )
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert await (await knowledge_data(unit)).active(active.scope, active.series) is None
        rows = [
            json.loads(v)
            for v in await unit.scope.db.scalars(
                select(audit_entries.c.wire).filter_by(tenant=w.ctx.tenant)
            )
        ]
        assert (
            len([r for r in rows if r.get("details", {}).get("status") == "refused by legal hold"])
            == 3
        )
    assert await w.chain() > 0


async def dependants(case, series):
    """An active item that a task uses, and an item resting on it that another task uses."""
    w, use = case.w, KnowledgeUse(case.w.service, RULES)
    base = await case.promote(await case.ready(series), 2)
    child = await case.propose(series + " above", dependencies=(ref(base),))
    for index, stage in enumerate(("verified", "accepted", "active")):
        await case.vote(child, stage, case.actors[index])
        child = await case.promote(child, index)
    tasks = [w.target("task", "tsk") for _ in range(2)]
    for task, item in zip(tasks, (base, child), strict=True):
        assert (await use.use(w.request(), task, item.scope, item.series)).item == item
    return base, child, tasks


async def lifecycle(w, *items):
    """The states of each item, and what the notices of each say about which target."""
    async with transaction(w.database.store, w.ctx, False) as unit:
        histories = [await (await unit.repository(m.KnowledgeItem)).history(i.id) for i in items]
        notices = await (await unit.repository(m.InvalidationNotice)).list()
        slots = [await (await knowledge_data(unit)).active(i.scope, i.series) for i in items]
    told = [
        {(e.target.id, e.operation) for n in notices if n.cause.id == i.id for e in n.effects}
        for i in items
    ]
    return [[r.state.value for r in h] for h in histories], told, slots


async def deletions(w):
    async with transaction(w.database.store, w.ctx, False) as unit:
        return await (await unit.repository(m.KnowledgeDeletion)).list()


async def committed(w, action):
    """The details of every committed audit entry of the action."""
    async with transaction(w.database.store, w.ctx, False) as unit:
        wires = await unit.scope.db.scalars(
            select(audit_entries.c.wire).filter_by(tenant=w.ctx.tenant)
        )
        rows = [json.loads(wire) for wire in wires]
    return [r["details"] for r in rows if r["action"] == action + ".committed"]


def stop(case, kind, item, reason="Withdrawn."):
    w = case.w
    return case.service.execute(w.request(), command(w, w.ctx, kind, item=ref(item), reason=reason))


@pytest.mark.case("knowledge-deletion")
async def test_a_deletion_stops_an_item_exactly_as_a_revocation_does(case):
    """229.39, 314.4. Raw: the same states, notice and slot as a revocation of the same graph, and
    a deletion record with its reason in the same commit. Delivered: no use is admitted, and the
    pass quarantines what rests on the item. Nothing is removed. Control: the revocation leaves
    no deletion record."""
    w, use, seen = case.w, KnowledgeUse(case.w.service, RULES), {}
    for kind in (m.RevokeKnowledge, m.DeleteKnowledge):
        base, child, tasks = await dependants(case, kind.__name__)
        assert not await deletions(w)
        result = await stop(case, kind, base, "No longer wanted.")
        names = {base.id: "base", child.id: "child", tasks[0].id: "user", tasks[1].id: "reader"}
        for item in (base, child):
            with contextlib.suppress(MissingRecord):
                assert await use.use(w.request(), tasks[0], item.scope, item.series) is None
        states, told, slots = await lifecycle(w, base, child)
        first = [states, [{(names[k], op) for k, op in x} for x in told], slots[0]]
        assert not (await Propagation(w.service, (w.ctx,)).tick()).failed
        states, told, slots = await lifecycle(w, base, child)
        seen[kind] = (first, states, [{(names[k], op) for k, op in x} for x in told], slots)
    assert seen[m.DeleteKnowledge] == seen[m.RevokeKnowledge]
    (first, states, told, slots) = seen[m.DeleteKnowledge]
    assert [s[-1] for s in states] == ["revoked", "quarantined"] and slots == [None, None]
    assert first[1] == [{("user", "invalidate"), ("child", "invalidate")}, set()]
    assert ("reader", "invalidate") in told[1]
    (record,) = await deletions(w)
    assert (record.item.id, record.item.revision) == (base.id, base.revision + 1)
    assert record.reason == "No longer wanted." and result == ref(record)
    named = [d for d in await committed(w, "knowledge.delete") if d.get("result")]
    assert [(d["result"], d["reason"]) for d in named] == [(asdict(result), record.reason)]
    # The history, the reviews, the claim and the evidence stay.
    assert await case.service.read(w.request(), ref(base)) == base
    for kind, key in ((m.Claim, case.claim), (m.Evidence, case.evidence)):
        assert (await row(w, kind, key)).id == key.id
    async with transaction(w.database.store, w.ctx, False) as unit:
        reviews = await (await unit.repository(m.KnowledgeReview)).list()
    assert len([r for r in reviews if r.item.id == base.id]) == 3
    assert await w.chain() > 0


@pytest.mark.case("knowledge-deletion")
@pytest.mark.parametrize("ends", ["release", "expiry"])
async def test_a_hold_refuses_a_deletion_until_it_ends(case, ends):
    w, holds = case.w, Holds(case.w.service)
    item = await case.promote(await case.ready(), 2)
    until = w.database.clock.now() + timedelta(days=1) if ends == "expiry" else None
    keep = command(w, w.ctx, m.PlaceHold, target=ref(item), reason="Keep it.", expires_at=until)
    hold = await holds.place(w.request(), keep)
    with pytest.raises(StorageConflict, match="legal hold"):
        await stop(case, m.DeleteKnowledge, item)
    assert not await deletions(w) and (await lifecycle(w, item))[0][0][-1] == "active"
    if ends == "release":
        done = command(w, w.ctx, m.ReleaseHold, hold=hold, reason="Done.")
        await holds.release(w.request(), done)
    else:
        w.database.clock.advance(timedelta(days=1))
    await stop(case, m.DeleteKnowledge, item)
    assert len(await deletions(w)) == 1 and (await lifecycle(w, item))[0][0][-1] == "revoked"


@pytest.mark.case("knowledge-deletion")
async def test_an_item_out_of_use_is_deleted_without_a_second_transition(case):
    """A revoked, a quarantined and a deleted item get the record only. A replaced one is still
    revoked, because an item marked for review can go on resting on it."""
    w = case.w
    for kind in (m.RevokeKnowledge, m.QuarantineKnowledge, m.DeleteKnowledge):
        item = await case.promote(await case.ready(kind.__name__), 2)
        await stop(case, kind, item)
        current = await row(w, m.KnowledgeItem, replace(ref(item), revision=item.revision + 1))
        before, count = await lifecycle(w, item), len(await deletions(w))
        await stop(case, m.DeleteKnowledge, current)
        assert await lifecycle(w, item) == before and len(await deletions(w)) == count + 1
        assert [d.item for d in await deletions(w)].count(ref(current)) == (
            2 if kind is m.DeleteKnowledge else 1
        )
    old = await case.promote(await case.ready(), 2)
    new = await case.promote(await case.ready(), 2, replaces=ref(old))
    superseded = await row(w, m.KnowledgeItem, replace(ref(old), revision=old.revision + 1))
    await stop(case, m.DeleteKnowledge, superseded)
    states, _, slots = await lifecycle(w, old, new)
    assert states[0][-2:] == ["superseded", "revoked"] and slots == [ref(new), ref(new)]


@pytest.mark.case("knowledge-deletion")
@pytest.mark.parametrize("route", ["candidate", "quarantined"])
async def test_a_rejected_item_is_deleted_with_the_record_only(case, route):
    """315.3: `rejected` has no way out and nothing can rest on it. Turned down as a candidate, or
    active first, then quarantined, then rejected: the deletion adds its record, no revision and
    no notice. Under a hold it is refused and writes nothing."""
    w, holds = case.w, Holds(case.w.service)

    async def latest(item):
        async with transaction(w.database.store, w.ctx, False) as unit:
            return (await (await unit.repository(m.KnowledgeItem)).history(item.id))[-1]

    async def written():
        async with transaction(w.database.store, w.ctx, False) as unit:
            kinds = (m.KnowledgeItem, m.KnowledgeTransition, m.InvalidationNotice)
            return [await (await unit.repository(kind)).list() for kind in kinds]

    item = await case.propose()
    if route == "quarantined":
        for index, stage in enumerate(("verified", "accepted", "active")):
            await case.vote(item, stage, case.actors[index])
            item = await case.promote(item, index)
        await stop(case, m.QuarantineKnowledge, item)
    await stop(case, m.RejectKnowledge, await latest(item))
    rejected = await latest(item)
    states, _, _ = await lifecycle(w, item)
    assert states[0][-2:] == [route, "rejected"] and ("active" in states[0]) == (
        route == "quarantined"
    )
    before = await written()
    keep = command(w, w.ctx, m.PlaceHold, target=ref(rejected), reason="Keep it.")
    hold = await holds.place(w.request(), keep)
    with pytest.raises(StorageConflict, match="legal hold"):
        await stop(case, m.DeleteKnowledge, rejected)
    assert not await deletions(w)
    done = command(w, w.ctx, m.ReleaseHold, hold=hold, reason="Done.")
    await holds.release(w.request(), done)
    await stop(case, m.DeleteKnowledge, rejected, "Not wanted.")
    (record,) = await deletions(w)
    assert (record.item, record.reason) == (ref(rejected), "Not wanted.")
    assert await written() == before


@pytest.mark.case("knowledge-deletion")
async def test_an_item_that_was_never_active_is_revoked_with_the_record(case):
    w = case.w
    item = await case.propose()
    await stop(case, m.DeleteKnowledge, item)
    states, _, slots = await lifecycle(w, item)
    assert states == [["raw", "candidate", "revoked"]] and slots == [None]
    (record,) = await deletions(w)
    assert record.item == replace(ref(item), revision=item.revision + 1)


@pytest.mark.case("knowledge-slot")
@pytest.mark.parametrize("kind", [m.RevokeKnowledge, m.QuarantineKnowledge, m.DeleteKnowledge])
async def test_a_stop_goes_through_whatever_the_slot_names(case, kind):
    """229.18, 314.5: the slot was put back from before the item replaced another. Raw: the item
    leaves use, its dependants are told and the slot is as it was. Delivered: nothing is served
    from it. Controls: an untouched slot is cleared, and the stale one takes no publication."""
    w, use = case.w, KnowledgeUse(case.w.service, RULES)
    old = await case.promote(await case.ready(), 2)
    item = await case.promote(await case.ready(), 2, replaces=ref(old))
    task = w.target("task", "tsk")
    assert (await use.use(w.request(), task, item.scope, item.series)).item == item
    untouched = await case.promote(await case.ready("untouched"), 2)
    async with transaction(w.database.store, w.ctx) as unit:
        await (await knowledge_data(unit)).swap(item.scope, item.series, ref(item), ref(old))
    await stop(case, kind, item)
    final = "quarantined" if kind is m.QuarantineKnowledge else "revoked"
    states, told, slots = await lifecycle(w, item)
    assert states[0][-1] == final and slots == [ref(old)]
    assert told == [{(task.id, "invalidate")}]
    with pytest.raises(MissingRecord, match="not active"):
        await use.use(w.request(), task, item.scope, item.series)
    candidate = await case.ready()
    for prior in (None, ref(old), ref(item)):
        with pytest.raises(StorageConflict):
            await case.promote(candidate, 2, replaces=prior)
    await stop(case, kind, untouched)
    states, _, slots = await lifecycle(w, untouched)
    assert states[0][-1] == final and slots == [None]


@pytest.mark.case("knowledge-refusal-replay")
async def test_replayed_refusal_stays_refused_after_release_and_a_new_command_deletes(case):
    """236.7 item 2: a refusal is the stored outcome of that command, not a pending one."""
    w = case.w
    holds = Holds(w.service)
    hold = await holds.place(
        w.request(),
        command(w, w.ctx, m.PlaceHold, target=case.obj, reason="Keep the inspection record."),
    )
    refused = command(w, w.ctx, m.DeleteSourceObject, target=case.obj, reason="Remove.")
    first = w.request()
    with pytest.raises(StorageConflict, match="legal hold"):
        await holds.delete_source(first, refused)
    await holds.release(
        w.request(), command(w, w.ctx, m.ReleaseHold, hold=hold, reason="Inspection complete.")
    )
    # The same request identifier, then the same idempotency key under a new request.
    for ctx in (first, w.request()):
        with pytest.raises(StorageConflict, match="A legal hold prevents deletion"):
            await holds.delete_source(ctx, refused)
    with pytest.raises(StorageConflict, match="different arguments"):
        await holds.delete_source(
            first, command(w, w.ctx, m.DeleteSourceObject, target=case.obj, reason="Remove.")
        )
    async with transaction(w.database.store, w.ctx, False) as unit:
        [*_, head] = await (await unit.repository(m.InformationObject)).history(case.obj.id)
        assert head.revision == case.obj.revision
    renewed = command(w, w.ctx, m.DeleteSourceObject, target=case.obj, reason="Remove.")
    deleted = await holds.delete_source(w.request(), renewed)
    async with transaction(w.database.store, w.ctx, False) as unit:
        [*_, head] = await (await unit.repository(m.InformationObject)).history(case.obj.id)
        assert head.revision > case.obj.revision
        rows = [
            json.loads(v)
            for v in await unit.scope.db.scalars(
                select(audit_entries.c.wire).filter_by(tenant=w.ctx.tenant)
            )
        ]
    statuses = [r.get("details", {}).get("status") for r in rows]
    assert statuses.count("refused by legal hold") == 1
    assert statuses.count("committed") >= 3
    with pytest.raises(StorageConflict, match="A legal hold prevents deletion"):
        await holds.delete_source(first, refused)
    assert await holds.delete_source(w.request(), renewed) == deleted


@pytest.mark.case("knowledge-lost-evidence")
async def test_tombstone_after_vote_blocks_promotion_but_allows_quarantine_and_rejection(case):
    w = case.w
    item = await case.propose()
    await case.vote(item, "verified", case.actors[0])
    await Holds(w.service).delete_source(
        w.request(),
        command(w, w.ctx, m.DeleteSourceObject, target=case.obj, reason="Source removed."),
    )
    with pytest.raises(MissingRecord):
        await case.promote(item, 0)
    q = await case.service.execute(
        w.request(), command(w, w.ctx, m.QuarantineKnowledge, item=ref(item), reason="Investigate.")
    )
    rejected = await case.service.execute(
        w.request(), command(w, w.ctx, m.RejectKnowledge, item=q, reason="Unsupported.")
    )
    assert (await row(w, m.KnowledgeItem, rejected)).state == "rejected"


@pytest.mark.case("knowledge-certificate")
async def test_review_reads_actual_certificate_envelope_and_result(case):
    from eaief.services.verification.certificates import certify

    w = case.w
    candidate = await case.propose()
    verifier = case.actors[0]
    async with transaction(w.database.store, w.ctx) as unit:
        original = await (await unit.repository(m.Claim)).get(case.claim)
        wrong = revise(original, conclusion="Open")
        proofs = []
        for claim in (wrong, original):
            proofs.append(
                await certify(
                    unit,
                    w.service,
                    w.ctx,
                    RULES.classes[0].profile,
                    m.JsonObject({}),
                    (case.claim, case.evidence),
                    (),
                    case.assessment,
                    m.JsonObject({"claim": claim.model_dump(mode="json")}),
                )
            )
    with pytest.raises(InvalidValue):
        await case.vote(candidate, "verified", verifier, proofs=(proofs[0],))
    await case.vote(candidate, "verified", verifier, proofs=(proofs[1],))
    assert (await case.promote(candidate, 0)).state == "verified"


@pytest.mark.case("knowledge-notice-progress")
async def test_notice_progress_keeps_its_basis_and_affected_set(world):
    from eaief.services.knowledge.notices import issue, progress
    from eaief.services.knowledge.records import Writer
    from eaief.services.requirements.store import Writes
    from tests.policy.examples import permit

    w = world
    await w.install(permit("*"))
    cause = w.target("knowledge", "knw")
    affected = (w.target("task", "tsk"), w.target("context", "ctx"))
    ctx = w.request()
    async with Writes(w.service).authorised(ctx, "knowledge.notice.apply", cause, write=True) as (
        unit,
        decision,
    ):
        writer = Writer(w.service, ctx, unit, decision, w.database.clock.now())
        first = await issue(
            unit, ctx, w.service.ids, writer.now, ref(decision), cause, "Withdrawn.", affected
        )
        sequence, _ = await (await unit.audit()).head()
        data = await knowledge_data(unit)
        assert await data.pending(1) == (first,)
        with pytest.raises(StorageConflict):
            await progress(writer, first, sequence, {cause})
        second = await progress(writer, first, sequence, {affected[0]})
        assert await progress(writer, second, sequence, {affected[0]}) == second
        assert await data.pending(1) == (second,)
        third = await progress(writer, second, sequence, {affected[1]})
        assert not await data.pending(1)
        records = await (await unit.repository(m.InvalidationNotice)).history(first.id)
        assert tuple(map(ref, records)) == (first, second, third)
        assert {(r.cause, r.affected, r.reason) for r in records} == {
            (cause, affected, "Withdrawn.")
        }
        assert [tuple(e.status for e in r.effects) for r in records] == [
            ("pending", "pending"),
            ("done", "pending"),
            ("done", "done"),
        ]
    assert await w.chain() > 0


@pytest.mark.case("knowledge-quorum")
async def test_configured_quorum_counts_people_and_rechecks_expiry(case):
    from datetime import timedelta

    w = case.w
    config = RULES.model_dump(mode="json")
    config["classes"][1]["verified"]["quorum"] = 2
    del config["classes"][1]["on_supersession"]
    configured = KnowledgeRules.model_validate_json(json.dumps(config))
    assert configured.rule("high_risk").on_supersession == "quarantine"
    case.service = Knowledge(w.service, configured)
    end = w.database.clock.now() + timedelta(minutes=30)
    candidate = await case.propose(valid_until=end)
    for _ in range(2):
        await case.vote(candidate, "verified", case.actors[0])
    with pytest.raises(PolicyDenied):
        await case.promote(candidate, 0)
    await case.vote(candidate, "verified", case.actors[1])
    verified = await case.promote(candidate, 0)
    assert verified.state == "verified"
    await case.vote(verified, "accepted", case.actors[2])
    w.database.clock.advance(timedelta(minutes=30))
    with pytest.raises(InvalidValue):
        await case.vote(verified, "accepted", case.actors[2])


@pytest.mark.case("knowledge-publication-rollback")
async def test_new_publication_failure_preserves_old_active_and_outbox(case, monkeypatch):
    from eaief.adapters.storage.knowledge import SQLKnowledgeData

    w = case.w
    active = await case.promote(await case.ready(), 2)
    successor = await case.ready()

    async def interrupted(*args):
        raise StorageConflict("Interrupted before swapping.")

    with monkeypatch.context() as patch:
        patch.setattr(SQLKnowledgeData, "swap", interrupted)
        with pytest.raises(StorageConflict, match="Interrupted"):
            await case.promote(successor, 2, replaces=ref(active))
    async with transaction(w.database.store, w.ctx, False) as unit:
        data = await knowledge_data(unit)
        assert await data.active(active.scope, active.series) == ref(active)
        assert not await (await unit.repository(m.InvalidationNotice)).list()
        repo = await unit.repository(m.KnowledgeItem)
        assert (await repo.history(active.id))[-1] == active
        assert (await repo.history(successor.id))[-1] == successor
        assert all(
            "active_to_superseded" not in json.loads(v)["type"]
            for v in await unit.scope.db.scalars(
                select(outbox.c.wire).filter_by(tenant=w.ctx.tenant)
            )
        )
    assert (await case.promote(successor, 2, replaces=ref(active))).state == "active"
