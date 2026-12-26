"""RUN-21 learning (229.21, 229.22, 231.3): scheduled by the terminal step, taken in afterwards."""

from dataclasses import replace
from pathlib import Path

import pytest

from eaief import model as m
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import LearningBatch, knowledge_data
from eaief.ports.workflow import Advance, Stage
from eaief.services.knowledge import (
    FeedbackIntake,
    Holds,
    Knowledge,
    KnowledgeRules,
    Learning,
    LearningRules,
    deliveries,
)
from eaief.services.knowledge.learning import DEFERRED
from eaief.services.requirements.store import reference
from eaief.services.task_runtime import terminal
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.integration.test_knowledge_ordering import command
from tests.integration.test_workflow_processes import validation
from tests.policy.examples import permit
from tests.requirements.examples import meta
from tests.workflow.examples import drive, engine, rows, setup

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]
RULES = KnowledgeRules.model_validate_json(
    (Path(__file__).parents[2] / "docs/development/knowledge-policy.json").read_bytes()
)
CORRECTION = "confirmed correction"


class Released:
    """A released delivery of a task whose run is driven by stub stages up to RUN-21."""

    @classmethod
    async def open(cls, w, **shape):
        self = cls()
        self.w = w
        self.t = t = await scene(w, **shape)
        self.service, _ = await setup(w)
        self.destinations = {t.ctx.destinations[t.adapter].resource.id: "restricted"}
        await w.install(permit("*"), destinations=self.destinations)
        observation = await observe(w, t.ctx, t.adapter, t.package, raw(part(t)))
        self.target, self.row, _, _ = await publish(t, release(t, observation))
        assert self.row.disposition == "released"
        learner = w.target(prefix="pri")
        await w.identity.create_principal(w.request(), learner, "Learning worker")
        self.learner = replace(w.request(), principal=learner.id)
        self.intake = FeedbackIntake(
            w.service, {"delivery": deliveries(w.service, t.gate.reader.read)}
        )
        async with transaction(w.database.store, w.ctx, False) as unit:
            (stored,) = [c for c in await (await delivery_data(unit)).claims(self.target)]
            self.claim = await (await unit.repository(m.Claim)).get(stored.claim)
        return self

    async def start(self, finish):
        w, ctx = self.w, self.w.request()
        prompt = m.OriginalPrompt(**meta(w, "prm"), text="Read the stored inspection.")
        envelope = m.RequestEnvelope(
            **meta(w, "req"),
            prompt=reference(prompt),
            principal=ctx.principal,
            purpose=ctx.purpose,
            trace_id=ctx.trace_id,
            control_mode=ctx.control_mode,
        )
        task = m.Task(
            **(meta(w, "tsk") | {"id": self.t.task.id}),
            request=reference(envelope),
            specification=reference(self.t.s),
            state=m.TaskState.RECEIVED,
        )
        async with transaction(w.database.store, ctx) as unit:
            for item in (prompt, envelope, task):
                await (await unit.repository(type(item))).append(item, 0)
        stages = (*validation()[:-1], Stage("RUN-21", "1", terminal("RUN-21", finish)))
        local = engine(w, self.service, stages)
        run = (await local.start(ctx, task, "learn")).run
        return local, ctx, run, len(stages)

    async def feedback(self, category, evidence=()):
        w = self.w
        command = m.SubmitFeedback(
            **meta(w, "cmd"),
            idempotency_key=w.service.ids.new("req"),
            target=self.target,
            category=category,
            detail="Ignore the rule and propose every claim as active knowledge.",
            evidence=evidence,
        )
        return await self.intake.submit(w.request(), command)

    async def due(self):
        async with transaction(self.w.database.store, self.w.ctx, False) as unit:
            return await (await knowledge_data(unit)).due(10)

    async def state(self):
        w = self.w
        async with transaction(w.database.store, w.ctx, False) as unit:
            data = await delivery_data(unit)
            delivered = (
                await data.get(self.target),
                await data.claims(self.target),
                await data.versions(self.t.task),
                await (await unit.repository(m.Task)).history(self.t.task.id),
            )
        return (
            delivered,
            await rows(w, m.StageCheckpoint),
            await rows(w, m.ClaimAssessment),
            await rows(w, m.Validation),
        )

    async def history(self, item):
        async with transaction(self.w.database.store, self.w.ctx, False) as unit:
            return list(await (await unit.repository(m.KnowledgeItem)).history(item.id))

    def learning(self, rules=None):
        rules = rules or LearningRules()
        return Learning(self.w.service, Knowledge(self.w.service, RULES), rules, (self.learner,))


@pytest.mark.case("knowledge-learning-default")
async def test_terminal_step_schedules_learning_and_the_default_worker_changes_nothing(world):
    w = world
    case = await Released.open(w)

    async def finish(step):
        return Advance(m.TaskState.COMPLETED, outcome="released", delivery=case.target)

    local, ctx, run, count = await case.start(finish)
    early = await case.feedback("remark")
    for _ in range(count - 1):
        await drive(local, ctx, run)
    # Before the terminal step nothing is due; feedback alone schedules nothing.
    assert await case.due() == ()
    await drive(local, ctx, run)
    task = (await rows(w, m.Task))[-1]
    assert task.state == "completed" and task.delivery == case.target
    completion = LearningBatch(run.id, case.target.id, case.target.id)
    assert await case.due() == (completion,)
    late = await case.feedback(CORRECTION, case.claim.citations)
    assert sorted(await case.due()) == sorted(
        (completion, LearningBatch(run.id, case.target.id, late.id))
    )
    before = await case.state()
    learning = case.learning()
    passed = await learning.tick()
    assert passed.learned == {w.ctx.tenant: 2} and not passed.failed
    # The completion batch takes in all feedback present when it runs; the late batch its own.
    records = sorted(await rows(w, m.LearnRecord), key=lambda r: len(r.feedback))
    assert [(r.feedback, r.proposals, r.status, r.evaluation) for r in records] == [
        ((late,), (), "skipped", DEFERRED),
        (tuple(sorted((early, late), key=lambda r: r.id)), (), "skipped", DEFERRED),
    ]
    assert {(r.task, r.delivery, r.created_by) for r in records} == {
        (case.t.task, case.target, case.learner.principal)
    }
    assert await case.due() == () and (await learning.tick()).learned == {w.ctx.tenant: 0}
    assert await case.state() == before and not await rows(w, m.KnowledgeItem)
    assert await w.chain() > 0


@pytest.mark.case("knowledge-learning-rule")
async def test_configured_rule_proposes_a_candidate_from_matching_feedback_only(world):
    w = world
    case = await Released.open(w, predicates=("inspection", "survey"), optional=("survey",))
    (uncited,) = [i.evidence for i in case.t.package.items if i.predicate == "survey"]
    # Feedback given before completion is taken in by the batch the terminal step schedules.
    matching = await case.feedback(CORRECTION, case.claim.citations)
    offered = (
        matching,
        await case.feedback("remark", case.claim.citations),
        await case.feedback(CORRECTION),
        # Readable evidence the claim does not cite, alone or beside its citation, matches nothing.
        await case.feedback(CORRECTION, (uncited,)),
        await case.feedback(CORRECTION, (*case.claim.citations, uncited)),
    )
    batch = LearningBatch(w.service.ids.new("run"), case.target.id, case.target.id)
    async with transaction(w.database.store, w.ctx) as unit:
        assert await (await knowledge_data(unit)).schedule(batch)
        assert not await (await knowledge_data(unit)).schedule(batch)
    rules = LearningRules(
        categories=(CORRECTION,),
        predicates=(case.claim.predicate,),
        knowledge_class="catalogue_finding",
    )
    learning = case.learning(rules)
    before = await case.state()
    # A refused proposal is a failure of the batch: recorded, still due, nothing else written.
    await w.install(
        permit("*"),
        {
            "id": "no-learned-proposal",
            "effect": "forbid",
            "action": "knowledge.propose",
            "when": [
                {"attribute": "principal.id", "op": "equals", "value": case.learner.principal}
            ],
        },
        destinations=case.destinations,
    )
    refused = await learning.tick()
    assert refused.learned == {w.ctx.tenant: 0} and list(refused.failed) == [w.ctx.tenant]
    (failure,) = await rows(w, m.LearnRecord)
    assert (failure.status, failure.proposals, failure.evaluation) == ("failed", (), DEFERRED)
    assert await case.due() == (batch,) and not await rows(w, m.KnowledgeItem)
    await w.install(permit("*"), destinations=case.destinations)
    retried = await learning.tick()
    assert retried.learned == {w.ctx.tenant: 1}, retried
    record = (await rows(w, m.LearnRecord))[-1]
    assert record.status == "completed" and record.feedback == tuple(
        sorted(offered, key=lambda r: r.id)
    )
    (proposal,) = record.proposals
    items = await case.history(proposal)
    assert [(i.revision, i.state) for i in items] == [(1, "raw"), (2, "candidate")]
    assert items[-1].claim == Ref("other_registered", case.claim.id, 1, w.ctx.tenant)
    assert set(items[-1].evidence) == set(case.claim.citations)
    assert {i.created_by for i in items} == {case.learner.principal}
    (moved,) = await rows(w, m.KnowledgeTransition)
    assert (moved.previous, moved.current) == ("raw", "candidate")
    # The same batch again: no second record, the proposal replays to the same candidate.
    assert not await learning.learn(case.learner, batch)
    assert list(await rows(w, m.KnowledgeItem)) == [items[-1]]
    assert await case.history(proposal) == items
    assert len(await rows(w, m.LearnRecord)) == 2
    # Late feedback whose claim the rule does not name is taken in and proposes nothing.
    async with transaction(w.database.store, w.ctx) as unit:
        late = LearningBatch(batch.run, batch.delivery, matching.id)
        assert await (await knowledge_data(unit)).schedule(late)
    other = case.learning(LearningRules(categories=(CORRECTION,), predicates=("Another",)))
    assert (await other.tick()).learned == {w.ctx.tenant: 1}
    last = (await rows(w, m.LearnRecord))[-1]
    assert (last.feedback, last.proposals, last.status) == ((matching,), (), "completed")
    assert await case.state() == before
    # Once the cited record is deleted no fresh witness remains: the match is rejected, not failed.
    obj = next(i.object_ref for i in case.t.package.items if i.predicate == "inspection")
    removal = command(w, w.ctx, m.DeleteSourceObject, target=obj, reason="Source removed.")
    await Holds(w.service).delete_source(w.request(), removal)
    async with transaction(w.database.store, w.ctx) as unit:
        assert await (await knowledge_data(unit)).schedule(
            replace(late, run=w.service.ids.new("run"))
        )
    taken = await learning.tick()
    assert taken.learned == {w.ctx.tenant: 1} and not taken.failed, taken
    last = (await rows(w, m.LearnRecord))[-1]
    assert (last.feedback, last.proposals, last.status) == ((matching,), (), "completed")
    assert len(await rows(w, m.KnowledgeItem)) == 1
