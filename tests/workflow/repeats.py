"""A task that is resumed after one of its actions left an effect (#114, 262.2)."""

from dataclasses import asdict, replace

from eaief import model as m
from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.model.policy import reference
from eaief.ports import transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.services.approvals import ApprovalRequests
from eaief.services.execution.journal import execution_ref
from eaief.services.planning import action_digest
from tests.catalog.examples import Workshop, finding
from tests.oracles.actions import external
from tests.storage.examples import changed
from tests.workflow.action_checks import approve, resume
from tests.workflow.examples import rows
from tests.workflow.planning_checks import delete_source, planning_source


class Repeats:
    """The task of one action case, stopped once after its first action and resumed on demand."""

    def __init__(self, w, ctx, tasks, op, command, s, sent, *, replans=1):
        self.w, self.ctx, self.tasks, self.op = w, ctx, tasks, op
        self.command, self.s, self.sent = command, s, sent
        self.shop = Workshop(w)
        self.resumes = 0
        self.undo = None
        self.blocks = {}
        tasks.actions.config = replace(tasks.actions.config, replans=replans)

    async def first(self, cause):
        """Run to the block. ``cause`` strikes after the first action settled, before RUN-18."""
        broker = self.tasks.actions.broker
        request = broker.request

        async def requested(*args, **kwargs):
            row = await request(*args, **kwargs)
            broker.request = request
            assert row.state == "verified"
            await getattr(self, cause)()
            return row

        broker.request = requested
        await self.tasks.run(self.ctx, self.command)
        if self.s.script["approval"]:
            await approve(self.w, self.s)
            await self.tasks.resume(self.ctx, resume(self.w, self.op))
        assert await self.state() == ("blocked", "RUN-18")
        (self.earlier,) = await self.executions()
        self.blocks = await self._verdicts()

    async def directly(self):
        """The task's first action by the requester's own calls, before the engine runs the task:
        a validated plan, one submission and, if policy asks for one, an approval by two people."""
        w, s, case = self.w, self.s, self.s.case
        task = asdict(self.op.task)
        plan = changed(case.plan, task=task)
        await case.planning.propose(w.request(), case.proposed(plan))
        await case.planning.validate(w.request(), case.validation(plan))
        intent = changed(s.intent, task=task, plan=asdict(case.ref("plan", plan)))
        self.asked = command = case.execution(intent)
        ballot = await self._approved(command) if s.script["approval"] else None
        self.earlier = await s.broker.request(w.request(), command, ballot)
        assert self.earlier.state == "verified"

    async def _approved(self, command):
        w, s, case, intent = self.w, self.s, self.s.case, command.intent
        seen = await s.broker.assess(w.request(), command)
        binding = m.ApprovalBinding(
            plan=intent.plan,
            intent_digest=action_digest(intent),
            policy_decision=reference(seen.decision),
        )
        ask = case.command(m.RequestApproval, binding=binding, reason="Review the first reading")
        ballot = await ApprovalRequests(w.service).request(w.request(), ask, seen.target)
        for person in s.people[:2]:
            vote = case.command(
                m.DecideApproval,
                request=ballot,
                binding_digest=digest(binding.model_dump(mode="json")),
                decision="approved",
                reason="Checked the first reading",
            )
            await s.broker.approvals.decide(w.request(person), vote)
        return ballot

    async def withdrawal(self):
        """The only source drops its record; the information stays stored."""
        (record,) = await rows(self.w, m.InformationObject)
        live = await self.shop.sources.current(self.w.request(), record.provenance.source)
        empty = m.JsonObject({"records": {}})
        live = await self.shop.sources.configure(self.w.request(), live, empty, {})
        await self.shop.ingest(live)
        await self.shop.derive(live)
        self.undo = self.another_source

    async def erasure(self):
        _, target = await planning_source(self.w)
        await delete_source(self.w, target)
        self.undo = self.another_source

    async def small_window(self, adapter=None):
        """A cause without a loss: a model's window no longer holds the package, by default the
        answering model's."""
        adapter, held = adapter or self.tasks.config.adapter, self.tasks.context.destinations
        before = held[adapter]
        held[adapter] = replace(before, budget=m.ContextBudget(maximum=1))

        async def restore():
            held[adapter] = before

        self.undo = restore

    async def another_source(self):
        (spec,) = await rows(self.w, m.TaskSpecification)
        records = {"repeat": finding(spec.subjects, "X")}
        source = await self.shop.source(records, spec.subjects, "inspection")
        await self.shop.ingest(source)
        await self.shop.derive(source)
        self.shop.later()

    async def again(self):
        """Remove the cause of the block once, then resume under a new key."""
        if self.undo is not None:
            await self.undo()
            self.undo = None
        self.resumes += 1
        command = changed(resume(self.w, self.op), idempotency_key=f"again-{self.resumes}")
        await self.tasks.resume(self.ctx, command)
        return await self.state()

    async def state(self):
        """The delivered state and the stage of the last checkpoint."""
        view = await self.tasks.read(self.ctx, self.op.task)
        return view.task.state, (await self.last()).stage

    async def last(self):
        marks = [x for x in await rows(self.w, m.StageCheckpoint) if x.run.id == self.op.run.id]
        return max(marks, key=lambda x: x.sequence)

    async def executions(self):
        """The latest revision of each execution that is not a compensation."""
        found = {}
        for row in await rows(self.w, m.Execution):
            if row.compensates is None and row.revision >= getattr(
                found.get(row.id), "revision", 0
            ):
                found[row.id] = row
        return list(found.values())

    async def manual(self):
        """The record the broker keeps when it cannot reverse an action itself."""
        async with transaction(self.w.database.store, self.w.ctx) as unit:
            note = m.JsonObject({"reason": "compensation_unsupported"})
            link = ActionLink(1, execution_ref(self.earlier), note)
            await (await action_data(unit)).append("compensation-manual", self.earlier.id, link)

    async def ballots(self):
        """The state of each approval request, in the order they were asked."""
        asked = {}
        for row in await rows(self.w, m.ApprovalRequest):
            if row.revision >= getattr(asked.get(row.id), "revision", 0):
                asked[row.id] = row
        return [x.state for x in sorted(asked.values(), key=lambda x: (x.created_at, x.id))]

    def counts(self):
        """Raw: the instrument's own calls and effects."""
        return tuple(len(x) for x in external(self.s.instrument.path))

    async def refusals(self):
        """The failed verdicts stored since the first block; its own are in ``blocks``."""
        found = await self._verdicts()
        return [text for key, text in found.items() if key not in self.blocks]

    async def _verdicts(self):
        failed = [v for v in await rows(self.w, m.Validation) if v.outcome == "failed"]
        return {v.id: v.detail for v in failed}

    async def spent(self):
        """Model calls and the task budget's booked figure."""
        ledger = self.tasks.config.calls.ledger
        (budget,) = [b for b in await rows(self.w, m.Budget) if b.level == "task"]
        account = await ledger.balance(
            self.w.request(), Ref("other_registered", budget.id, budget.revision, budget.tenant)
        )
        assert not account.held and not account.overrun
        return len(self.sent), account.spent

    def ran(self):
        target = execution_ref(self.earlier)
        return (
            "storage-conflict An action of this task has already run: "
            f"{target.id}@{target.revision}."
        )

    def unsettled(self):
        """The refusal while the first action's compensation is open."""
        target = execution_ref(self.earlier)
        return (
            "storage-conflict An earlier action of this task is not settled: "
            f"{target.id}@{target.revision}."
        )
