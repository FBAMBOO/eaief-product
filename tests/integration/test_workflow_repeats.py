"""A resumed task whose action already ran, and the block after it (#114, rulings 262 and 302)."""

from dataclasses import asdict
from datetime import timedelta

import pytest

from eaief import model as m
from eaief.adapters.storage.operations import migrate
from eaief.adapters.storage.schema import knowledge_indexes
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.services.execution.effects import standing_effects
from eaief.services.execution.journal import execution_ref
from tests.acceptance.test_retrieval_findings import plan_for
from tests.integration.test_knowledge_tasks import revoke, route
from tests.integration.test_workflow_actions import ERASED
from tests.requirements.examples import revise
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed
from tests.workflow.action_checks import approve
from tests.workflow.active_knowledge import in_use
from tests.workflow.embedded import embedded_analysis
from tests.workflow.examples import rows
from tests.workflow.outcomes import correct, reversal_of
from tests.workflow.planning_checks import erased_routes
from tests.workflow.repeats import Repeats

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
@pytest.mark.parametrize("cause", ["withdrawal", "erasure", "small_window"])
async def test_a_resumed_task_does_not_repeat_its_action_without_an_approval(
    world, tmp_path, cause, record_property
):
    """#114, 262.3 rows 1, 2 and 4: the policy permits the action without an approval.

    The first action is verified, then RUN-18 blocks the task for ``cause``. Each resume reaches
    RUN-15 and blocks there. Raw: the instrument's calls and effects; delivered: the task state
    and the stored verdict. ``small_window`` loses no evidence.
    """

    async def exercise(*args):
        r = Repeats(*args, replans=2)
        await r.first(cause)
        counts, spent = r.counts(), await r.spent()
        costs = []
        for resumed in (1, 2):
            assert await r.again() == ("blocked", "RUN-15")
            assert await r.executions() == [r.earlier] and r.counts() == counts
            assert await r.refusals() == [r.ran()] * resumed
            now = await r.spent()
            costs.append((now[0] - spent[0], now[1] - spent[1]))
            spent = now
        # One futile resume costs one planning call and one unit of the call budget.
        record_property("futile-resume-cost", str(costs))
        assert costs == [(1, 1), (1, 1)]

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
@pytest.mark.parametrize("part", ["asks", "runs"])
async def test_a_resumed_task_repeats_its_action_on_a_new_approval(world, tmp_path, part):
    """#114, 262.3 row 3: the earlier approval does not carry over; a new one admits the action,
    and every RUN-15 record after the first action names its execution.

    ``asks``: the task blocked after its action; the resume waits for a new approval. ``runs``:
    the task's first action ran on an earlier plan through the broker; the approved second one
    runs and the task completes. A resume that goes on to completion is the next test's.
    """

    async def exercise(*args):
        r = Repeats(*args)
        if part == "asks":
            await r.first("withdrawal")
            first = r.counts()
            assert await r.again() == ("awaiting_approval", "RUN-15")
        else:
            await r.directly()
            first = r.counts()
            await r.tasks.run(r.ctx, r.command)
            assert await r.state() == ("awaiting_approval", "RUN-15")
        named = (execution_ref(r.earlier), r.earlier.digest)
        assert named in (await r.last()).outputs
        assert await r.executions() == [r.earlier] and r.counts() == first
        assert await r.ballots() == ["consumed", "pending"] and not await r.refusals()
        if part == "runs":
            await approve(r.w, r.s)
            assert await r.again() == ("completed", "RUN-21")
            executions = await r.executions()
            assert len(executions) == 2 and {x.state for x in executions} == {"verified"}
            assert not set.intersection(*(set(x.approvals) for x in executions))
            assert r.counts() == tuple(2 * n for n in first) and not await r.refusals()
            assert await r.ballots() == ["consumed", "consumed"]
        admitted = [x for x in await route(r.w, r.op.run) if x.stage == "RUN-15"]
        expected = {"asks": [False, False, True], "runs": [True, True]}
        assert [named in x.outputs for x in admitted] == expected[part]

    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
async def test_a_resumed_task_runs_an_action_that_left_no_effect(world, tmp_path):
    """#114, 262.3 row 6, the positive control: the first execution was withdrawn before its
    submission, so the resumed task runs the permitted action, once."""

    async def exercise(*args):
        r = Repeats(*args)
        broker = r.tasks.actions.broker
        queue = broker.queue

        async def queued(*args, **kwargs):
            row = await queue(*args, **kwargs)
            broker.queue = queue
            await r.erasure()
            return row

        broker.queue = queued
        await r.tasks.run(r.ctx, r.command)
        assert await r.state() == ("blocked", "RUN-17")
        (withdrawn,) = await r.executions()
        assert withdrawn.state == "cancelled_before_submit" and r.counts() == (0, 0)
        assert await r.again() == ("completed", "RUN-21")
        states = sorted(x.state for x in await r.executions())
        assert states == ["cancelled_before_submit", "verified"] and r.counts()[1] == 1
        assert await r.refusals() == [ERASED]

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
@pytest.mark.parametrize("compensation", ["queued", "cancelled"])
async def test_no_action_is_admitted_while_an_earlier_one_is_unsettled(
    world, tmp_path, compensation
):
    """#114, 262.2 item 4: a blocked task can be resumed while an operator reverses its action.

    ``queued``: the compensation waits when the task is resumed, and RUN-15 blocks before it asks
    anybody. ``cancelled``, the control: the compensation was cancelled first, so the effect is
    settled and in place, and the resume asks for an approval and names the first execution.
    """

    async def exercise(*args):
        r = Repeats(*args)
        await r.first("withdrawal")
        asked, before, broker = await rows(r.w, m.ApprovalRequest), r.counts(), r.s.broker
        command = reversal_of(r.s, r.earlier, await rows(r.w, m.RequestExecution))
        child = await broker.compensation(r.w.request(), command, submit=False)
        assert child.state == "queued"
        if compensation == "queued":
            assert await r.again() == ("blocked", "RUN-15")
            assert await r.refusals() == [r.unsettled()]
            assert await rows(r.w, m.ApprovalRequest) == asked
        else:
            child = await broker.cancel(r.w.request(), execution_ref(child))
            assert child.state == "cancelled_before_submit"
            assert await r.again() == ("awaiting_approval", "RUN-15")
            assert (execution_ref(r.earlier), r.earlier.digest) in (await r.last()).outputs
            assert not await r.refusals()
        assert r.counts() == before

    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
@pytest.mark.parametrize("case", ["action-unconditional", "action-approved"])
async def test_the_queue_write_checks_the_earlier_actions_again(world, tmp_path, case):
    """#114, 262.2 item 3: RUN-15 admitted the action, and the queue write refuses it.

    RUN-15 saw no earlier action, as an admission from before the rule. Approved: the reversal of
    the first action was queued before the task planned again.
    """
    approved = case == "action-approved"

    async def exercise(*args):
        r = Repeats(*args)
        await r.first("withdrawal")
        steps, broker = r.tasks.actions, r.tasks.actions.broker
        queue, asked, counts = broker.queue, [], r.counts()

        async def unseen(item, command):
            return ()

        async def reversing(*args, **kwargs):
            asked.append(await r.state())
            broker.queue = queue
            return await queue(*args, **kwargs)

        if approved:
            command = reversal_of(r.s, r.earlier, await rows(r.w, m.RequestExecution))
            child = await broker.compensation(r.w.request(), command, submit=False)
            assert child.state == "queued"
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(steps, "_earlier", unseen)
            if approved:
                assert await r.again() == ("awaiting_approval", "RUN-15")
                await approve(r.w, r.s)
            broker.queue = reversing
            assert await r.again() == ("blocked", "RUN-17")
        assert asked == [("executing", "RUN-15")]
        assert await r.executions() == [r.earlier] and r.counts() == counts
        assert await r.refusals() == [r.unsettled() if approved else r.ran()]

    await embedded_analysis(world, case, tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A8", "AC-16")
@pytest.mark.case("erased-answer-basis")
@pytest.mark.parametrize("case", ["action-approved", "action-unconditional"])
async def test_an_erasure_after_an_action_blocks_the_answer_and_names_its_cause(
    world, tmp_path, case
):
    """261.4 (a): the package an action rested on loses an item to an erasure before RUN-18.

    Raw: the action stays verified and the instrument is not called again. Delivered: the task
    blocks without an answer and the stored verdict names the erasure without content. An explicit
    resume then follows the rule of #114. `action-approved`: the only source is erased and every
    service read is walked. `action-unconditional`: an independent source of the same finding
    stays readable throughout. Control: the last test of the erased-plan-basis case.
    """
    approved = case == "action-approved"

    async def exercise(*args):
        r = Repeats(*args)
        await r.first("erasure")
        counts = r.counts()
        assert r.earlier.state == "verified" and len(r.sent) == 1
        assert list(r.blocks.values()) == [ERASED] and not await rows(r.w, m.Delivery)
        if approved:
            (made,) = [x for x in await route(r.w, r.op.run) if x.stage == "RUN-12"]
            package = made.outputs[-1][0]
            shown = await erased_routes(r.w, r.ctx, r.tasks, r.op, r.s, package)
            assert shown == dict.fromkeys(shown, False)
            assert await r.again() == ("awaiting_approval", "RUN-15")
            assert not await r.refusals()
        else:
            r.undo = None
            assert await r.again() == ("blocked", "RUN-15")
            assert await r.refusals() == [r.ran()]
        assert r.counts() == counts and await r.executions() == [r.earlier]

    await embedded_analysis(world, case, tmp_path, exercise=exercise, second=not approved)


@pytest.mark.ac("WP13-A8", "AC-16")
@pytest.mark.case("resume-without-a-source")
@pytest.mark.parametrize("cause", ["withdrawal", "erasure"])
async def test_a_resume_without_a_readable_source_ends_as_the_pipeline_can_search(
    world, tmp_path, cause
):
    """262.4 item 3: the resume finds a retrievable gap. A pipeline that offers a search blocks.

    Contrast, first: the shared scene's pipeline declares two rounds and no search for the gap,
    which is a configuration error for any task, resumed or new.
    """

    async def exercise(*args):
        r = Repeats(*args)
        await r.first(cause)
        r.undo, seen = None, r.counts()
        (source,) = {x.provenance.source for x in await rows(r.w, m.InformationObject)}
        plan = plan_for(r.w, (source,), "inspection", ("live",))
        plan = revise(plan, task=asdict(r.op.task))
        searched = []

        async def planner(ctx, spec, member, gap, number):
            searched.append((gap.reason, number))
            return (plan,)

        r.tasks.config.enrichment.planner = planner
        assert await r.again() == ("blocked", "RUN-11")
        assert searched and {reason for reason, _ in searched} == {"missing"}
        assert r.counts() == seen and await r.executions() == [r.earlier]
        assert not await rows(r.w, m.Delivery)

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A8")
@pytest.mark.case("resume-without-a-source")
async def test_a_pipeline_without_a_search_is_misconfigured_for_a_new_task_too(world, tmp_path):
    """The contrast of 262.4 item 3 on a task that never blocked: the cause is the pipeline."""

    async def exercise(*args):
        r = Repeats(*args)
        await r.withdrawal()
        await r.tasks.run(r.ctx, r.command)
        view = await r.tasks.read(r.ctx, r.op.task)
        (failure,) = [x.transition_reason for x in await rows(r.w, m.Task) if x.state == "failed"]
        assert (view.task.state, failure) == ("failed", "stage_failure")
        assert not await r.executions()

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


async def standing(w, task):
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        found = await standing_effects(unit, task, "another action")
    return [(e.execution.id, e.settled) for e in found]


@pytest.mark.ac("WP13-A5", "WP13-A8")
@pytest.mark.case("repeated-action")
@pytest.mark.parametrize("reversal", ["receipt", "manual"])
async def test_an_effect_stands_until_its_reversal_is_proven(world, tmp_path, reversal):
    """303.2 R3: a compensation counts only while its latest receipt matches, and a manual
    correction, which nobody has observed, leaves the effect unsettled."""
    irreversible = reversal == "manual"
    effect = "irreversible_write" if irreversible else "reversible_write"
    s = await scenario(world, tmp_path / "instrument", approval=False, effect=effect)
    original, task = await s.submit(), s.case.task
    assert await standing(world, task) == [(original.id, True)]
    intent = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="restore")
    command = s.case.command(
        m.RequestCompensation,
        execution=execution_ref(original),
        compensation=intent,
        reason="Restore the earlier value",
    )
    child = await s.broker.compensation(world.request(), command)
    if irreversible:
        assert child == original and await standing(world, task) == [(original.id, False)]
        return
    assert child.state == "verified" and await standing(world, task) == []

    async def read_back(comparison):
        """A later readback of the compensation, as the broker stores one."""
        async with transaction(world.database.store, world.ctx) as unit:
            data, receipts = await action_data(unit), await unit.repository(m.Receipt)
            last = await data.latest("execution-receipt", child.id)
            seen = await receipts.get(last.target)
            row = changed(seen, id=world.service.ids.new("rcp"), comparison=comparison)
            await receipts.append(row, 0)
            target = Ref("receipt", row.id, 1, row.tenant)
            link = ActionLink(last.sequence + 1, target, m.JsonObject({}))
            await data.append("execution-receipt", child.id, link)

    await read_back("different")
    assert await standing(world, task) == [(original.id, False)]
    await read_back("match")
    assert await standing(world, task) == []


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
async def test_an_approval_does_not_admit_an_action_beside_an_unsettled_one(world, tmp_path):
    """303.2 R3: the earlier action turns unsettled while the ballot waits. The check after the
    ballot refuses at RUN-15; without it the task would go on and the queue write would refuse,
    which blocks at RUN-17. Control: the `runs` case of the new approval."""

    async def exercise(*args):
        r = Repeats(*args)
        await r.directly()
        counts = r.counts()
        await r.tasks.run(r.ctx, r.command)
        assert await r.state() == ("awaiting_approval", "RUN-15")
        await r.manual()
        await approve(r.w, r.s)
        assert await r.again() == ("blocked", "RUN-15")
        assert await r.refusals() == [r.unsettled()]
        assert await r.executions() == [r.earlier] and r.counts() == counts

    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "WP13-A8")
@pytest.mark.case("repeated-action")
async def test_a_compensation_before_the_resume_lets_the_action_run(world, tmp_path):
    """303.2 R1, the order the task guide gives: compensate first, then resume. The policy permits
    the action, so it runs a second time without a question and the task completes. The first
    action ran through the broker; the task blocks at RUN-12, before it plans again."""

    async def exercise(*args):
        r = Repeats(*args)
        await r.directly()
        await r.small_window(r.tasks.actions.config.planner)
        await r.tasks.run(r.ctx, r.command)
        assert await r.state() == ("blocked", "RUN-12")
        reverse = reversal_of(r.s, r.earlier, [r.asked])
        assert (await r.s.broker.compensation(r.w.request(), reverse)).state == "verified"
        assert await r.again() == ("completed", "RUN-21")
        assert [x.state for x in await r.executions()] == ["verified", "verified"]
        assert not await r.refusals()

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


@pytest.mark.ac("AC-15", "WP13-A8")
@pytest.mark.case("repeated-action")
async def test_a_knowledge_stop_after_an_action_does_not_repeat_it(world, tmp_path):
    """303.3 item 2: a way back to RUN-15 without a block. An item the task used is revoked while
    its action runs. The engine returns the task to RUN-05 by itself, and the rule holds there."""

    async def exercise(*args):
        r = Repeats(*args)
        case, active = await in_use(r.w, r.op.task)
        broker = r.tasks.actions.broker
        request = broker.request

        async def requested(*args, **kwargs):
            row = await request(*args, **kwargs)
            broker.request = request
            await revoke(r.w, case, active)
            return row

        broker.request = requested
        await r.tasks.run(r.ctx, r.command)
        (r.earlier,) = await r.executions()
        counts = r.counts()
        assert r.earlier.state == "verified"
        if await r.state() != ("blocked", "RUN-15"):
            go_on = changed(r.command, id=r.w.service.ids.new("cmd"), idempotency_key="go-on")
            await r.tasks.run(r.ctx, go_on)
        assert await r.state() == ("blocked", "RUN-15")
        trail = [(x.stage, x.next_stage) for x in await route(r.w, r.op.run)]
        assert [stage for stage, after in trail if after == "RUN-05"] == ["RUN-04", "RUN-18"]
        states = [x.state for x in await rows(r.w, m.Task)]
        assert states.count("blocked") == 1
        assert await r.executions() == [r.earlier] and r.counts() == counts
        assert await r.refusals() == [r.ran()]

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "AC-22")
@pytest.mark.case("repeated-action")
async def test_an_action_from_before_the_upgrade_still_counts(world, tmp_path):
    """303.3 item 3: `main` has no knowledge tables, so nothing says which executions belong to a
    plan. The upgrade derives that from the stored executions, and the resume meets the rule."""

    async def exercise(*args):
        r = Repeats(*args)
        await r.first("small_window")
        counts, admin = r.counts(), r.w.database.admin
        async with admin.begin() as connection:
            for name in knowledge_indexes:
                await connection.exec_driver_sql(f"DROP TABLE {name}")
            await connection.exec_driver_sql("UPDATE alembic_version SET version_num='0012'")
        assert "0013" in await migrate(admin, "upgrade")
        assert await r.again() == ("blocked", "RUN-15")
        assert await r.refusals() == [r.ran()]
        assert await r.executions() == [r.earlier] and r.counts() == counts

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "AC-16")
@pytest.mark.case("erased-tool-reply")
@pytest.mark.parametrize("basis", ["erased", "intact"])
async def test_a_tool_reply_is_withheld_once_the_basis_of_its_plan_is_erased(
    world, tmp_path, basis
):
    """303.2 R6 (229.36): the tool repeats the parameters in its reply.

    Raw: the stored executions keep the reply, and the broker still reverses and recovers with it.
    Delivered: every route that returns an execution leaves it out after the erasure, with the
    state, references and digest of the stored revision. `intact`, the control, returns it whole.
    """

    async def exercise(*args):
        r = Repeats(*args)
        w, s, broker = r.w, r.s, r.s.broker
        s.instrument.reply = lambda hand: canonical_json(hand.intent.parameters.unpack()).decode()
        await r.first("small_window")
        if basis == "erased":
            await r.erasure()
        (command,) = await rows(w, m.RequestExecution)
        target, shown = execution_ref(r.earlier), {}
        shown["read"] = await broker.read(w.request(), target)
        for name in ("assess", "queue", "request"):
            shown[name] = await getattr(broker, name)(w.request(), command)
        for name in ("submit", "resume", "cancel"):
            shown[name] = await getattr(broker, name)(w.request(), target)
        again = s.case.command(m.ReconcileExecution, execution=target, reason="Read it again.")
        shown["reconcile"] = await broker.reconcile(w.request(), again)
        s.instrument.script["restore", "readback"] = "unavailable"
        shown["compensation"] = await correct(w, s, r.earlier)
        del s.instrument.script["restore", "readback"]
        w.database.clock.advance(timedelta(hours=1))
        (shown["recover"],) = await broker.recover(w.request(), 10)
        assert shown["recover"].id == shown["compensation"].id != r.earlier.id
        assert shown["recover"].state == "verified"

        async with transaction(w.database.store, w.ctx, write=False) as unit:
            executions = await unit.repository(m.Execution)
            stored = {n: await executions.get(execution_ref(x)) for n, x in shown.items()}
        said = canonical_json(command.intent.parameters.unpack()).decode()
        for name, row in shown.items():
            kept = stored[name]
            assert kept.output.unpack()["value"] == said, name
            assert row.digest == kept.digest, name
            wire = row.model_dump_json()
            if basis == "intact":
                assert row == kept == m.Execution.model_validate_json(wire), name
            else:
                # The digest names the stored revision, so what is left does not parse (#132).
                with pytest.raises(InvalidValue, match="digest does not match"):
                    m.Execution.model_validate_json(wire)
                assert row.output is None and "output" not in row.model_dump(mode="json"), name
                fields = set(type(row).model_fields) - {"output"}
                assert all(getattr(row, f) == getattr(kept, f) for f in fields), name

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)
