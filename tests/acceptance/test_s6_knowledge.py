"""Play the generated S6 knowledge scripts through the engine and compare the store with the key."""

import hashlib
import json
from dataclasses import replace
from datetime import timedelta

import pytest

from eaief import Engine
from eaief import model as m
from eaief.kernel.errors import (
    EAIEFError,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
    StorageWorkerUnavailable,
)
from eaief.kernel.refs import Ref
from eaief.model.context_address import context_ref
from eaief.services.knowledge import Knowledge, Learning, LearningRules
from eaief.services.knowledge.records import ref
from tests.catalog.examples import witnesses
from tests.integration.test_knowledge_verification import vouch
from tests.knowledge.lifecycle import DATA, KEY, ROOT, RULES, STAGES, Play, SameIds, play
from tests.oracles.knowledge import account, compare, everything
from tests.policy.examples import make_world
from tests.requirements.examples import meta, revise
from tests.workflow.examples import OPTIONS, rows

pytestmark = [
    pytest.mark.acceptance,
    pytest.mark.anyio,
    pytest.mark.ac("AC-15", "AC-16"),
    pytest.mark.case("S6"),
]
EPISODES = DATA["episodes"]


def test_generated_knowledge_manifest():
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    registry = json.loads((ROOT.parent / "reference-digests.json").read_bytes())
    assert hashlib.sha256((ROOT / "manifest.json").read_bytes()).hexdigest() == registry["S6"]
    for name, address in manifest["files"].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == address
    assert KEY.keys() == {*EPISODES, "promotions", "learning", "assertions"}
    # No outcome of the key is empty over the whole set, so none is compared with nothing.
    rows = [row for name in EPISODES for row in KEY[name]]
    assert all(any(row[k] for row in rows) for k in rows[0])


AUDITED = {
    "revoke": "knowledge.revoke.committed",
    "supersede": "knowledge.publish.committed",
    "delete": "source.delete.committed",
    "hold": "hold.place.committed",
    "release": "hold.release.committed",
    "expire": "hold.expire.committed",
}


async def answer(p, name):
    return await p.engine.tasks.delivered(p.ctx, p.tasks[name])


async def raw(p, name):
    delivery = (await p.engine.tasks.read(p.ctx, p.tasks[name])).task.delivery
    reader = p.engine.delivery.reader
    return (await reader.read(p.w.request(), p.tasks[name], delivery, raw=True)).raw_answer


async def refusal(call):
    try:
        return await call
    except EAIEFError as error:
        return type(error).__name__


@pytest.mark.parametrize("name", ["revocation", "supersession", "deletion"])
async def test_a_change_reaches_exactly_its_dependants(world, tmp_path, name):
    episode = EPISODES[name]
    [report] = [t for t in episode["tasks"].values() if t["state"] == "delivered"]

    async def exercise(p):
        await p.build(episode)
        given = await answer(p, "report")
        assert given.disposition == "released" and given.delivered_answer and not given.flags
        assert await raw(p, "report") == given.delivered_answer
        after = await account(p.w)
        for step, expected in zip(episode["steps"], KEY[name], strict=True):
            before, labels = after, p.labels()
            if expected["refused"]:
                with pytest.raises(StorageConflict, match="legal hold"):
                    await p.act(step, episode)
            else:
                await p.act(step, episode)
            if expected["items"]:
                # From the change's own commit: whatever the pass will stop is refused already.
                for item in expected["items"].keys() - {step["target"]}:
                    assert await refusal(p.use("report", item)) in ("MissingRecord", "UseRefused")
                assert not (await p.engine.tasks.notices.tick()).failed
            after = await account(p.w)
            # Who did it and why is in the audit, for a refusal as for a change.
            done = after.audited - before.audited
            assert done[AUDITED[step["do"]]], (step, done)
            made = {i.id for n, i in p.items.items() if n not in labels}
            compare(labels, p.products, before, after, expected, made)
        # The answer cites the seal record only. A flag alters nothing in it; once a record of its
        # package is erased, what the model wrote is no longer returned as it stood.
        now, whole = await answer(p, "report"), await raw(p, "report")
        assert bool(now.flags) == bool(expected["flagged"])
        assert now.delivered_answer == given.delivered_answer
        assert whole == (None if expected["withheld"] else given.delivered_answer)

    await play(world, tmp_path, report["uses"], exercise)


@pytest.mark.parametrize("passed", [True, False], ids=["after-the-pass", "before-the-pass"])
async def test_an_open_task_goes_on_without_the_stopped_item(world, tmp_path, passed):
    """The worker dies after the package was built on the item. The item is revoked. Another
    engine takes the task up again, before or after the pass, and delivers without the item."""
    episode = EPISODES["resumption"]
    [step], [expected] = episode["steps"], KEY["resumption"]

    async def exercise(p):
        await p.build(episode | {"tasks": {}})
        [name] = expected["held"]
        await p.create(name)
        await p.fund(name)
        drive = p.engine.tasks._drive

        async def crash(stage, item):
            if stage == "RUN-13":
                raise StorageWorkerUnavailable()
            return await drive(stage, item)

        p.engine.tasks._drive = crash
        with pytest.raises(StorageWorkerUnavailable):
            await p.engine.tasks.run(p.ctx, p.run(name))
        [first] = await p.packages(name)
        assert ref(p.items["base"]) in {i.knowledge for i in first.items}
        before = await account(p.w)
        await p.act(step, episode)
        if passed:
            assert not (await p.engine.tasks.notices.tick()).failed
            after = await account(p.w)
            compare(p.labels(), {name: ("", first)}, before, after, expected | {"invalid": [name]})
        # Neither the dead worker's package nor the slot serves the item: not to a reader, not to
        # the model call it was built for, not to an engine that has seen nothing yet.
        old, task = context_ref(first), p.tasks[name]
        assert (await p.t.ctx.reopen(p.w.request(), task, old)).invalidated
        call = p.engine.config.model.complete_context
        with pytest.raises((MissingRecord, StorageConflict)):
            await call(p.w.request(), task, first.stage, p.t.adapter, old)
        assert not await rows(p.w, m.ModelObservation)
        assert await p.use(name, "base") is None
        p.w.database.clock.advance(timedelta(seconds=OPTIONS["lease_seconds"] + 1))
        fresh = Engine(p.engine.config)
        done = await fresh.tasks.run(p.ctx, p.run(name))
        assert done.status == "completed", done
        packages = [k for k in await p.packages(name) if k != first]
        assert packages and not {i.knowledge for k in packages for i in k.items} - {None}
        given = await fresh.tasks.delivered(p.ctx, p.tasks[name])
        assert given.disposition == "released" and given.delivered_answer and not given.flags
        assert len(await rows(p.w, m.ModelObservation)) == 1
        assert not (await account(p.w)).pending

    await play(world, tmp_path, ["base"], exercise)


@pytest.mark.parametrize("name", list(DATA["assertions"]))
async def test_an_active_item_decides_no_answer(world, tmp_path, name):
    """Case 041: the item says the pair is approved and rests on a record that says no such thing.
    The answer that repeats it is withheld; the neighbouring pair's own finding is delivered.
    Every item of the largest episode is active beside it, and the task uses them all (229.26)."""
    asserted, episode = DATA["assertions"][name], EPISODES["revocation"]

    async def exercise(p):
        w, t = p.w, p.t
        await p.populate(episode)
        found = {e.locator: (e, k) for e, k in await witnesses(w)}
        if asserted["asserts"]:
            e, k = found[asserted["record"]]
            said = {"predicate": asserted["predicate"], "conclusion": json.dumps("approved")}
        else:
            [key] = t.resolved.witnesses
            e, k = next(pair for pair in found.values() if pair[1] == key)
            said = {}
        assert e.is_final and set(e.subjects) == set(t.s.subjects) <= set(e.authority.subjects)
        p.cases["finding"] = await vouch(w, p.cases["seal"], e, k, **said)
        await p.publish("assertion", {"record": "finding", "class": "critical", "rests_on": []})
        assert len(p.items) == len(episode["items"]) + 1
        assert {i.state for i in p.items.values()} == {"active"}
        await p.create("report", t.s)
        await p.fund("report")
        done = await p.engine.tasks.run(p.ctx, p.run("report"))
        assert done.status == "completed", done
        (selection,) = [
            s for s in await rows(w, m.KnowledgeSelection) if s.task == p.tasks["report"]
        ]
        assert {(r.outcome, r.item) for r in selection.rows} == {
            ("used", ref(i)) for i in p.items.values()
        }
        assert ref(p.items["assertion"]) in {i.knowledge for i in t.package.items}
        held = {i.evidence for i in t.package.items}
        assert all(i.evidence for i in p.items.values())
        assert not {k: i for k, i in p.items.items() if set(i.evidence) - held}
        given = await answer(p, "report")
        assert given.disposition == KEY["assertions"][name]
        [written] = await rows(w, m.ModelObservation)
        shown = written.output if KEY["assertions"][name] == "released" else None
        assert given.delivered_answer == shown and "approved" in written.output

    await play(world, tmp_path, ["assertion", *episode["items"]], exercise, case=name)


@pytest.mark.parametrize("stopped", [True, False], ids=["revoked", "control"])
async def test_a_task_waiting_for_a_person_goes_on_without_the_stopped_item(
    world, tmp_path, stopped
):
    """229.42: the task used the item and waits for an answer when the item is revoked. On the
    answer it is assessed again and delivers without the item. Control: with nothing revoked, the
    same answer leads to a delivery that rests on the item."""
    episode = EPISODES["resumption"]
    [step], [expected] = episode["steps"], KEY["resumption"]

    async def exercise(p):
        w = p.w
        await p.build(episode | {"tasks": {}})
        [name] = expected["held"]
        await p.create(name, await p.asking(["base"]))
        assert await p.use(name, "base") == p.items["base"]
        await p.fund(name)
        await p.engine.tasks.run(p.ctx, p.run(name))
        view = await p.engine.tasks.read(p.ctx, p.tasks[name])
        assert view.task.state == "waiting_human" and not await rows(w, m.ModelObservation)
        assert await p.use(name, "base") == p.items["base"]
        if stopped:
            before = await account(w)
            await p.act(step, episode)
            assert not (await p.engine.tasks.notices.tick()).failed
            compare(p.labels(), {}, before, await account(w), expected)
        marks = {x.id for x in await rows(w, m.StageCheckpoint)}
        reply = m.ClarifyTask(
            **meta(w, "cmd"),
            task=p.tasks[name],
            question=view.waiting.id,
            answer="Yes",
            idempotency_key="answer",
        )
        await p.engine.tasks.clarify(p.ctx, reply)
        go_on = m.ResumeTask(
            **meta(w, "cmd"), task=p.tasks[name], reason="Answered.", idempotency_key="go on"
        )
        done = await Engine(p.engine.config).tasks.resume(p.ctx, go_on)
        assert done.status == "completed", done
        steps = [x for x in await rows(w, m.StageCheckpoint) if x.id not in marks]
        ran = [x.stage for x in sorted(steps, key=lambda x: x.sequence)]
        assert "RUN-05" in ran and ran.index("RUN-05") < ran.index("RUN-13")
        [package] = await p.packages(name)
        shown = None if stopped else ref(p.items["base"])
        assert package.items and {i.knowledge for i in package.items} == {shown}
        given = await answer(p, name)
        assert given.disposition == "released" and given.delivered_answer and not given.flags
        assert len(await rows(w, m.ModelObservation)) == 1 and not (await account(w)).pending

    await play(world, tmp_path, ["base"], exercise)


REFUSED = {
    "no vote": (PolicyDenied, "Review quorum not met at accepted"),
    "author votes": (PolicyDenied, "ineligible for verified"),
    "agent votes": (PolicyDenied, "ineligible for verified"),
    "verifier votes": (PolicyDenied, "ineligible for accepted"),
    "vote for another item": (InvalidValue, "Review does not match the next promotion"),
    "role withdrawn": (PolicyDenied, "ineligible for active"),
    "claim about other subjects": (InvalidValue, "Support must match the cited evidence"),
}


ITEM = {"record": "seal", "class": "critical", "rests_on": []}


async def attempt(p, name, row):
    """Bring the item to the stage before, then try the stage with the row's one fault."""
    w, case, fault, stage = p.w, p.cases["seal"], row["fault"], row["stage"]
    if stage == "candidate":
        other = await vouch(w, case, *p.evidence["seal"], subjects=("North", "Valve"))
        await p.propose(name, ITEM, claim=other.claim)
        return
    index = STAGES.index(stage)
    for earlier in STAGES[:index]:
        await p.step(name, "seal", earlier)
    current, actor = p.items[name], case.actors[index]
    if fault == "vote for another item":
        read = revise(current, content_digest=p.items["other"].content_digest)
        await case.vote(read, stage, actor)
    elif fault == "role withdrawn":
        await case.vote(current, stage, actor)
        person = Ref("other_registered", actor.principal, 1, w.ctx.tenant)
        await w.identity.assign_roles(w.request(), person, ())
    elif fault != "no vote":
        # The author of the own-review item is the person who otherwise verifies.
        actor = case.actors[3] if fault == "agent votes" else case.actors[0]
        await case.vote(current, stage, actor)
    # Whoever voted, or should have, asks for the promotion.
    case = replace(case, actors=(actor,) * 3)
    await case.promote(current, index)


@pytest.mark.parametrize(
    "stages", [("candidate", "verified"), ("accepted", "active")], ids=["first", "last"]
)
async def test_each_promotion_needs_its_own_review(world, stages):
    """Each fault alone is refused and leaves the item where it was. Without it the same item
    becomes active, and only then is it served."""
    from tests.acceptance.test_verification_delivery import scene

    t = await scene(world)
    p = Play(world, world.ctx, None, t)
    await p.records("seal", "valve")
    await p.propose("other", {"record": "valve", "class": "critical", "rests_on": []})
    p.tasks["reader"] = world.target("task", "tsk")
    for row in (r for r in DATA["promotions"] if r["stage"] in stages):
        name, expected = row["id"], KEY["promotions"][row["id"]]
        author = p.cases["seal"].actors[0] if row["fault"] == "author votes" else None
        if row["stage"] != "candidate":
            await p.propose(name, ITEM, ctx=author)
        before = await account(world)
        error, message = REFUSED[row["fault"]]
        with pytest.raises(error, match=message):
            await attempt(p, name, row)
        if row["stage"] == "candidate":
            assert (await account(world)).items == before.items
            await p.propose(name, ITEM)
        else:
            assert (await account(world)).items[p.items[name].id][-1] == expected["stays"]
            assert await p.use("reader", name) is None
        if row["fault"] == "role withdrawn":
            person = p.cases["seal"].actors[STAGES.index(row["stage"])]
            who = Ref("other_registered", person.principal, 2, world.ctx.tenant)
            await world.identity.assign_roles(world.request(), who, ("reviewer", "publisher"))
        if author:
            # The control: the same content proposed by somebody else.
            await p.propose(name, ITEM)
        first = STAGES.index(row["stage"]) if row["stage"] in STAGES else 0
        for stage in STAGES[first:]:
            await p.step(name, "seal", stage)
        assert p.items[name].state == expected["then"]
        assert await p.use("reader", name) == p.items[name]


async def test_a_tenant_with_the_same_identifiers_is_never_touched(world, tmp_path):
    """Two tenants hold the same dataset under the same identifiers. One of them changes."""
    episode, key = EPISODES["neighbour"], KEY["neighbour"]
    twin = await make_world(world.database)
    now = world.database.clock.now()
    for w in (world, twin):
        w.service.ids = SameIds(now)

    async def first(p):
        await p.build(episode)

        async def second(q):
            await q.build(episode)
            assert q.labels() == p.labels() and q.w.ctx.tenant != p.w.ctx.tenant
            before, after = await everything(q.w), await account(p.w)
            assert before["knowledge_dependencies"] and before["knowledge_active"]
            for step, expected in zip(episode["steps"], key, strict=True):
                earlier = after
                await p.act(step, episode)
                assert not (await p.engine.tasks.notices.tick()).failed
                after = await account(p.w)
                compare(p.labels(), {}, earlier, after, expected)
            assert await everything(q.w) == before
            for name in ("base", "above"):
                assert await q.use("survey", name) == q.items[name]
                assert await refusal(p.use("survey", name)) is None

        (tmp_path / "twin").mkdir()
        await play(twin, tmp_path / "twin", ["base"], second)

    await play(world, tmp_path, ["base"], first)


async def test_feedback_becomes_knowledge_only_through_the_reviews(world, tmp_path):
    """A task runs while an accepted item waits for its slot and does not see it. Feedback on its
    answer, one with an instruction in its text, leads to one candidate. No task is served that
    item, or one from a person or an agent, before the last review."""
    learning, expected = DATA["learning"], KEY["learning"]
    fresh = {"record": "seal", "class": "routine", "rests_on": []}

    async def exercise(p):
        w = p.w
        await p.records("seal")
        case = p.cases["seal"]
        await p.propose("person", fresh, series="base")
        await p.propose("agent", fresh, ctx=case.actors[3])
        assert p.items["agent"].created_by == case.actors[3].principal
        await p.create("report")
        for stage in STAGES[:2]:
            await p.step("person", "seal", stage)
        await p.deliver("report")
        assert not [i.knowledge for i in p.t.package.items if i.knowledge]
        given = await answer(p, "report")
        view = await p.engine.tasks.read(p.ctx, p.tasks["report"])
        sent = {}
        for row in learning["feedback"]:
            said = m.SubmitFeedback(
                **meta(w, "cmd"),
                idempotency_key=row["id"],
                target=Ref("other_registered", view.task.delivery.id, 1, w.ctx.tenant),
                category=row["category"],
                detail=learning["instruction"],
                evidence=(case.evidence,) if row["cites"] else (),
            )
            sent[row["id"]] = await p.engine.feedback.submit(w.request(), said)
        before = await account(w)
        worker = w.target(prefix="pri")
        await w.identity.create_principal(w.request(), worker, "Learning worker")
        rules = LearningRules(
            categories=(learning["category"],),
            predicates=(learning["predicate"],),
            knowledge_class="routine",
        )
        ctx = replace(w.request(), principal=worker.id)
        done = await Learning(w.service, Knowledge(w.service, RULES), rules, (ctx,)).tick()
        assert not done.failed and done.learned[w.ctx.tenant]
        after = await account(w)
        [made] = after.items.keys() - before.items.keys()
        assert after.items[made] == ("raw", "candidate")
        assert replace(after, items=before.items, moves=before.moves, audited=before.audited) == (
            before
        )
        led = {f.id for r in await rows(w, m.LearnRecord) if r.proposals for f in r.feedback}
        assert {n for n in expected["proposes"]} <= {n for n, f in sent.items() if f.id in led}
        [item] = [i for i in await rows(w, m.KnowledgeItem) if i.id == made]
        assert item.created_by == worker.id and item.evidence == (case.evidence,)
        # The proposal repeats a claim of the answer, so that claim's own assessment supports it.
        [check] = [a for a in await rows(w, m.ClaimAssessment) if a.claim == item.claim]
        p.cases["learning"] = replace(case, claim=item.claim, assessment=ref(check))
        p.items["learning"] = item
        assert await answer(p, "report") == given
        assert await p.engine.tasks.read(p.ctx, p.tasks["report"]) == view
        await p.create("reader")
        for name in learning["proposers"]:
            state = str(p.items[name].state)
            left = STAGES if state == "candidate" else STAGES[STAGES.index(state) + 1 :]
            for stage in (None, *left):
                if stage:
                    await p.step(name, "learning" if name == "learning" else "seal", stage)
                served = await p.use("reader", name)
                offered = expected["offered"][str(p.items[name].state)]
                assert served == (p.items[name] if offered == "used" else None)

    await play(world, tmp_path, ["base"], exercise)
