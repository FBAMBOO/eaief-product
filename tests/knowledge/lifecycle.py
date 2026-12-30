"""Play the S6 dataset: its records, items, reviewers and tasks through the embedded engine."""

import json
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path

import pytest

from eaief import model as m
from eaief.kernel.clock import ControllableClock
from eaief.kernel.errors import MissingRecord
from eaief.kernel.ids import IdGenerator
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.services.knowledge import Holds, Knowledge, KnowledgeRules, KnowledgeUse
from eaief.services.knowledge.records import ref
from eaief.services.requirements.store import reference
from eaief.services.verification import ProfilePolicy
from tests.catalog.examples import finding, witnesses
from tests.integration.test_budget_ledger import definition
from tests.integration.test_knowledge_derived import support
from tests.integration.test_knowledge_ordering import command, prepare, row
from tests.requirements.examples import meta, profile, requirement, slots, source, spec
from tests.workflow.active_knowledge import activate
from tests.workflow.embedded import embedded_analysis

ROOT = Path(__file__).resolve().parents[2] / "datasets" / "s6-knowledge"
DATA = json.loads((ROOT / "lifecycle.json").read_bytes())
KEY = json.loads((ROOT / "answer-key.json").read_bytes())
RECORDS = DATA["records"]
RULES = KnowledgeRules.model_validate_json(json.dumps(DATA["policy"]))
STAGES = ("verified", "accepted", "active")


class SameIds(IdGenerator):
    """The same identifiers in the same order in each tenant that uses an instance of its own."""

    def __init__(self, now):
        super().__init__(ControllableClock(now))
        self.new("obj")
        self._sequence = 1 << 40


@dataclass
class Play:
    """One tenant's part: labels of the dataset on one side, stored references on the other."""

    w: object
    ctx: object
    engine: object
    t: object
    cases: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)
    items: dict = field(default_factory=dict)
    tasks: dict = field(default_factory=dict)
    products: dict = field(default_factory=dict)
    held: dict = field(default_factory=dict)

    async def records(self, *names):
        """Register the records the scene does not hold yet, then the people who review them."""
        w, t = self.w, self.t
        t.ctx.knowledge = KnowledgeUse(w.service, RULES)
        held = {(tuple(sorted(e.subjects)), e.predicate) for e, _ in await witnesses(w)}
        for name in names:
            r = RECORDS[name]
            if (tuple(sorted(r["subjects"])), r["predicate"]) not in held:
                body = finding(r["subjects"], r["conclusion"]) | {"predicate": r["predicate"]}
                await source(t.catalogue, {name: body}, r["subjects"], r["predicate"])
        t.catalogue.later()
        found = {(tuple(sorted(e.subjects)), e.predicate): (e, k) for e, k in await witnesses(w)}
        for name in names:
            r = RECORDS[name]
            e, k = found[tuple(sorted(r["subjects"])), r["predicate"]]
            assert e.is_final and json.loads(e.conclusion) == r["conclusion"]
            if not self.cases:
                case = replace(await prepare(w, e, k), service=Knowledge(w.service, RULES))
            else:
                case = await support(next(iter(self.cases.values())), e, k)
            self.cases[name], self.evidence[name] = case, (e, k)

    async def propose(self, name, item, *, series=None, ctx=None, **fields):
        w, case, ctx = self.w, self.cases[item["record"]], ctx or self.w.ctx
        proposal = command(
            w,
            ctx,
            m.ProposeKnowledge,
            **{"claim": case.claim, "evidence": (case.evidence,)} | fields,
            series=series or name,
            knowledge_class=item["class"],
            dependencies=tuple(ref(self.items[d]) for d in item["rests_on"]),
        )
        made = await case.service.execute(w.request(ctx), proposal)
        self.items[name] = await row(w, m.KnowledgeItem, made)
        return self.items[name]

    async def step(self, name, record, stage, **fields):
        """The stage's own reviewer approves and promotes."""
        case, index = self.cases[record], STAGES.index(stage)
        await case.vote(self.items[name], stage, case.actors[index])
        self.items[name] = await case.promote(self.items[name], index, **fields)
        return self.items[name]

    async def publish(self, name, item, *, replaces=None):
        """Every review of the dataset's policy, each by another person."""
        series = name if replaces is None else self.items[replaces].series
        await self.propose(name, item, series=series)
        for stage in STAGES:
            prior = {"replaces": ref(self.items[replaces])} if replaces else {}
            await self.step(name, item["record"], stage, **(prior if stage == "active" else {}))
        return self.items[name]

    async def create(self, name, specification=None):
        w, ctx = self.w, self.ctx
        prompt = m.OriginalPrompt(**meta(w, "prm"), text="Which finding covers North and South?")
        envelope = m.RequestEnvelope(
            **meta(w, "req"),
            prompt=reference(prompt),
            principal=ctx.principal,
            purpose=ctx.purpose,
            control_mode=ctx.control_mode,
            trace_id=ctx.trace_id,
        )
        create = m.CreateTask(
            **meta(w, "cmd"),
            prompt=reference(prompt),
            request=reference(envelope),
            idempotency_key=name,
        )
        op = await self.engine.tasks.create(ctx, create, prompt, envelope, specification or spec(w))
        self.tasks[name] = op.task
        return op

    async def asking(self, series):
        """A specification whose profile needs a person's word before its evidence counts."""
        w, t = self.w, self.t
        asked = spec(w, "Confirmed inspection")
        word = m.Predicate(field="compare", operator="eq", operand="Yes")
        members = (requirement(w, priority="conditional", condition=word),)
        chosen = slots(*series, scope=RULES.default_scope)
        policy = profile(w, asked, members, knowledge=chosen)
        await t.ctx.requirements.profiles.install(w.request(), policy, members)
        t.verify.policies[reference(policy), asked.task_type] = ProfilePolicy(
            m.StrategyVersion(name="Test profile", version="1"), "routine"
        )
        return asked

    async def fund(self, name):
        ledger, w = self.engine.budget, self.w
        for level in ("task", "stage", "tenant"):
            await ledger.configure(w.request(), definition(w, self.tasks[name], level, 3))

    def run(self, name):
        w = self.w
        return m.RunTask(**meta(w, "cmd"), task=self.tasks[name], idempotency_key="run " + name)

    async def deliver(self, name):
        """Run the task to its end. Its package and its delivery are what a stop can reach."""
        await self.fund(name)
        done = await self.engine.tasks.run(self.ctx, self.run(name))
        assert done.status == "completed", done
        task = (await self.engine.tasks.read(self.ctx, self.tasks[name])).task
        self.products[name] = (task.delivery.id, self.t.package)
        return task

    async def packages(self, name):
        """Every package built for the task, in order, from the store."""
        async with transaction(self.w.database.store, self.w.ctx, write=False) as unit:
            data = await context_data(unit)
            return [await data.get(k) for k in await data.versions(self.tasks[name])]

    async def use(self, name, item):
        w, active = self.w, self.items[item]
        served = await self.t.ctx.knowledge.use(
            w.request(), self.tasks[name], active.scope, active.series
        )
        return served and served.item

    async def cancel(self, name):
        cancel = m.CancelTask(
            **meta(self.w, "cmd"),
            task=self.tasks[name],
            idempotency_key="withdraw",
            reason="No longer asked.",
        )
        assert (await self.engine.tasks.cancel(self.ctx, cancel)).status == "cancelled"

    async def build(self, episode):
        """The graph before anything happens to it."""
        await self.populate(episode)
        for name, task in episode["tasks"].items():
            await self.create(name)
            if task["state"] == "delivered":
                await self.deliver(name)
                assert {i.knowledge for i in self.t.package.items if i.knowledge} == {
                    ref(self.items[u]) for u in task["uses"]
                }
                continue
            for item in task["uses"]:
                assert await self.use(name, item) == self.items[item]
            if task["state"] == "cancelled":
                await self.cancel(name)

    async def populate(self, episode):
        """The episode's records and its items, each active.

        The items a step names go through every review. The rest are proposed and then activated
        as `active_knowledge` does it, which test_knowledge_tasks compares with a review.
        """
        records = dict.fromkeys(["seal", *(i["record"] for i in episode["items"].values())])
        await self.records(*records)
        named = {s["target"] for s in episode["steps"] if "target" in s}
        waiting = dict(episode["items"])
        while waiting:
            name = next(n for n, i in waiting.items() if not waiting.keys() & set(i["rests_on"]))
            item = waiting.pop(name)
            if name in named:
                await self.publish(name, item)
            else:
                self.items[name] = await activate(self.w, await self.propose(name, item))

    async def act(self, step, episode):
        """One change of the script. A refusal is raised as the service raises it."""
        w, do = self.w, step["do"]
        holds = Holds(w.service, maintenance=w.ctx.principal)
        if do == "revoke":
            stop = command(
                w,
                w.ctx,
                m.RevokeKnowledge,
                item=ref(self.items[step["target"]]),
                reason="Withdrawn.",
            )
            await Knowledge(w.service, RULES).execute(w.request(), stop)
        elif do == "supersede":
            name = step["target"]
            await self.publish("new " + name, episode["items"][name], replaces=name)
        elif do == "delete":
            obj = self.cases[step["target"]].obj
            await holds.delete_source(
                w.request(),
                command(w, w.ctx, m.DeleteSourceObject, target=obj, reason="Source removed."),
            )
        elif do == "hold":
            days = step["days"]
            until = None if days is None else w.database.clock.now() + timedelta(days=days)
            place = command(
                w,
                w.ctx,
                m.PlaceHold,
                target=ref(self.items[step["target"]]),
                reason="Keep the record.",
                expires_at=until,
            )
            self.held[step["hold"]] = await holds.place(w.request(), place)
        elif do == "release":
            done = command(w, w.ctx, m.ReleaseHold, hold=self.held[step["hold"]], reason="Closed.")
            await holds.release(w.request(), done)
        else:
            assert do == "expire"
            w.database.clock.advance(timedelta(days=step["days"]))
            # The hold ends at its time, not when the worker comes round.
            with pytest.raises(MissingRecord, match="Preservation has ended"):
                await holds.inspect(w.request(), self.held[step["hold"]])
            assert await holds.expire(w.request(), w.tenant, 10) == 1

    def labels(self):
        return {k: v.id for k, v in (self.items | self.tasks).items()}


async def play(world, tmp_path, series, exercise, *, case="supported"):
    """Open the scene of the seal record with an engine and hand both to the test."""
    done = []

    async def opened(w, ctx, engine, t, action, create, prompt, envelope, sent):
        await exercise(Play(w, ctx, engine, t))
        done.append(True)

    knowledge = slots(*series, scope=RULES.default_scope)
    await embedded_analysis(world, case, tmp_path, knowledge=knowledge, interruption=opened)
    assert done
