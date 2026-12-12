"""Kill a broker at committed journal points, then count calls and effects independently."""

import asyncio
import json
import os
import signal
import sys
from dataclasses import asdict
from datetime import timedelta

import pytest

from eaief.model import RequestCompensation
from eaief.ports import transaction
from eaief.ports.action_storage import action_data
from eaief.services.execution.journal import Point, execution_ref
from tests.integration.test_execution_recovery import reconcile, restart
from tests.simulators.actions.scenario import scenario
from tests.simulators.actions.worker import fixture_document
from tests.storage.examples import changed

pytestmark = [pytest.mark.resilience, pytest.mark.anyio]


class Stopped(BaseException):
    """Simulate losing the application stack at a confirmed commit."""


CASES = {
    Point.QUEUED: "request",
    Point.LEASE_ACQUIRED: "request",
    Point.PRE_SUBMIT_STOPPED: "preflight",
    Point.SUBMIT_AUTHORIZED: "request",
    Point.SUBMIT_OBSERVED: "request",
    Point.SETTLED: "request",
    Point.READBACK_AUTHORIZED: "request",
    Point.READBACK_OBSERVED: "request",
    Point.RECONCILE_STARTED: "reconcile",
    Point.STATUS_AUTHORIZED: "reconcile",
    Point.STATUS_OBSERVED: "reconcile",
    Point.REPLAY_AUTHORIZED: "replay",
    Point.REPLAY_OBSERVED: "replay",
    Point.CANCEL_AUTHORIZED: "cancel",
    Point.CANCEL_OBSERVED: "cancel",
    Point.COMPENSATION_LINKED: "compensate",
    Point.COMPENSATE_AUTHORIZED: "compensate",
    Point.COMPENSATE_OBSERVED: "compensate",
}


async def worker(world, s, action, command, point=None, replay=False):
    data = await fixture_document(world, s)
    data.update(
        action=action,
        command=command,
        point=point.value if point else None,
        mode=s.instrument.mode,
        replay=replay,
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "tests.simulators.actions.worker",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=os.environ
        | {
            "EAIEF_FIXTURE_DATABASE": world.database.store.engine.url.render_as_string(
                hide_password=False
            )
        },
    )
    process.stdin.write(json.dumps(data).encode() + b"\n")
    await process.stdin.drain()
    if await process.stdout.readline() != b"ready\n":
        await process.wait()
        pytest.fail("Synthetic worker failed during composition")
    return process


async def release(process):
    stdout, _ = await process.communicate(b"go\n")
    return process.returncode, stdout.decode().strip()


async def exercise(world, tmp_path, point, *, native):
    action = CASES[point]
    idempotent = action == "replay"
    s = await scenario(
        world,
        tmp_path / "instrument",
        approval=False,
        idempotent=idempotent,
        cap_unit="unavailable" if action == "preflight" else "calls",
    )
    instrument = s.instrument
    broker = s.broker
    ref = execution_ref(s.queued)
    command = s.command
    if action in ("request", "preflight"):
        cmd_intent = changed(
            s.intent, id=s.case.ex.ids.new("act"), idempotency_key="fresh measurement"
        )
        command = s.case.execution(cmd_intent)
        operation = "request"
    elif action == "compensate":
        original = await s.submit()
        cmd_intent = changed(
            s.intent, id=s.case.ex.ids.new("act"), idempotency_key="reverse measurement"
        )
        command = s.case.command(
            RequestCompensation,
            execution=execution_ref(original),
            compensation=cmd_intent,
            reason="Correct measured value",
        )
        operation = "compensate"
    else:
        cmd_intent = s.intent
        instrument.mode = "replay_needed" if idempotent else "lost_reply"
        row = await s.submit()
        assert row.state == "unknown_effect"
        world.database.clock.advance(timedelta(seconds=61))
        ref = execution_ref(row)
        command = reconcile(s, row)
        operation = "cancel" if action == "cancel" else "reconcile"

    def stop(at):
        if at == point:
            raise Stopped

    if native:
        process = await worker(
            world,
            s,
            operation,
            asdict(ref) if operation == "cancel" else command.model_dump(mode="json"),
            point,
            idempotent,
        )
        status, _ = await release(process)
        assert status == -signal.SIGKILL, (operation, point, status)
    else:
        broker.after_commit = stop
        with pytest.raises(Stopped):
            if operation == "request":
                await broker.request(world.request(), command)
            elif operation == "reconcile":
                await broker.reconcile(world.request(), command, replay=idempotent)
            elif operation == "cancel":
                await broker.cancel(world.request(), ref)
            else:
                await broker.compensation(world.request(), command)
    # A fresh broker must find the same durable point on a separate connection.
    fresh = restart(s)
    ctx = world.request()
    async with transaction(world.database.store, ctx, write=False) as unit:
        data = await action_data(unit)
        attached = await data.get("intent-execution", cmd_intent.id, 1)
        assert attached
        assert await data.latest("execution-point-" + point.value, attached.target.id)
    ref = attached.target
    before = instrument.calls(ref.id)
    before_effect = instrument.effect_count(ref.id)
    assert before.count(("submit",)) <= 1 and before_effect <= 1
    world.database.clock.advance(timedelta(seconds=61))
    instrument.mode = "normal"
    await fresh.recover(ctx, 5)
    final = await fresh.read(world.request(), ref)
    if final.state == "queued":
        final = await fresh.submit(world.request(), ref)
    assert final.state in ("verified", "effect_mismatch", "failed_pre_submit", "manual")
    after = instrument.calls(ref.id)
    assert after.count(("submit",)) <= 1 and after.count(("compensate",)) <= 1
    assert instrument.effect_count(ref.id) == int(final.state == "verified")
    from tests.oracles.actions import effect_count

    assert effect_count(instrument.path, ref.id) == int(final.state == "verified")
    # A second restart of a terminal execution has no effect.
    assert not await restart(s).recover(world.request(), 5)
    assert after == instrument.calls(ref.id)


@pytest.mark.parametrize("point", list(Point), ids=str)
async def test_each_committed_point_recovers(world, tmp_path, point):
    assert set(CASES) == set(Point)
    await exercise(world, tmp_path, point, native=False)


@pytest.mark.parametrize(
    "point",
    [
        Point.LEASE_ACQUIRED,
        Point.SUBMIT_AUTHORIZED,
        Point.STATUS_AUTHORIZED,
        Point.READBACK_OBSERVED,
        Point.REPLAY_AUTHORIZED,
        Point.CANCEL_OBSERVED,
        Point.COMPENSATE_AUTHORIZED,
        Point.SETTLED,
    ],
    ids=str,
)
async def test_worker_death_releases_claim_at_each_kind(world, tmp_path, point):
    await exercise(world, tmp_path, point, native=True)


async def test_independent_processes_contend_for_one_unadmitted_execution(world, tmp_path):
    s = await scenario(world, tmp_path / "instrument", approval=False)
    cmd = s.case.execution(
        changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="concurrent observations")
    )
    workers = await asyncio.gather(
        *(worker(world, s, "request", cmd.model_dump(mode="json")) for _ in range(2))
    )
    results = await asyncio.gather(*(release(process) for process in workers))
    assert results[0][0] == results[1][0] == 0 and results[0][1] == results[1][1]
    identifier = results[0][1]
    assert s.instrument.calls(identifier) == [("submit",), ("readback",)]
    assert s.instrument.effect_count(identifier) == 1
