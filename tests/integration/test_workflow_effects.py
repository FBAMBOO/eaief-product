"""What an earlier action left behind, and how a task meets it again (#114, rulings 303 and 309)."""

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
from tests.integration.test_knowledge_tasks import revoke, route
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed
from tests.workflow.action_checks import approve
from tests.workflow.active_knowledge import in_use
from tests.workflow.embedded import embedded_analysis
from tests.workflow.examples import rows
from tests.workflow.outcomes import correct, reversal_of
from tests.workflow.repeats import Repeats

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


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
