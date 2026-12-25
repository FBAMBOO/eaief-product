import asyncio
import json
from unittest.mock import create_autospec

import anyio
import pytest

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLUnit
from eaief.adapters.storage.audit import AuditChain
from eaief.adapters.storage.outbox import EventQueue
from eaief.kernel.errors import PolicyDenied
from eaief.ports import Telemetry
from eaief.services.policy import Enforcement, enforcement

pytestmark = [pytest.mark.anyio, pytest.mark.resilience]

PRIVATE = "private synthetic fault detail"
SIGNAL = "eaief.policy.enforcement.failure"


def assert_public_refusal(error):
    assert (
        error.decision
        and error.problem_details() == PolicyDenied(decision=error.decision).problem_details()
    )
    assert error.__cause__ is None and error.__context__ is None


def assert_failure_attributes(attributes, phase, error_type, request_id, *, last_phase=None):
    phases = ("reader", "evaluation", "writer", "record", "commit")
    times = attributes["elapsed_seconds"]
    storage = attributes["storage_elapsed_seconds"]
    assert attributes == {
        "phase": phase,
        "exception_type": error_type,
        "elapsed_seconds": times,
        "request_id": request_id,
        "storage_elapsed_seconds": storage,
    }
    assert set(storage) <= {
        "reader_checkout",
        "reader_begin",
        "reader_fetch",
        "reader_release",
        "commit_entry",
        "commit_driver",
        "commit_return",
    }
    assert all(isinstance(value, float) and value >= 0 for value in storage.values())
    assert set(times) == set(phases[: phases.index(last_phase or phase) + 1])
    assert all(isinstance(seconds, (float, int)) and seconds >= 0 for seconds in times.values())


@pytest.mark.parametrize(
    ("stage", "phase", "error_type"),
    [
        ("reader", "reader", LookupError),
        ("engine", "evaluation", ArithmeticError),
        ("evaluation", "evaluation", RuntimeError),
        ("writer", "writer", ConnectionError),
        ("audit", "record", OSError),
        ("outbox", "record", ValueError),
        ("commit", "commit", TimeoutError),
    ],
)
async def test_internal_failure_reports_only_its_phase_and_type(
    world, monkeypatch, stage, phase, error_type
):
    store = world.database.store
    clock = world.database.clock
    telemetry = create_autospec(Telemetry, instance=True, spec_set=True)
    service = Enforcement(store, clock, lambda: BuiltinEngine(clock), telemetry=telemetry)
    before = await world.chain()
    injected = []

    async def fail(*args, **kwargs):
        injected.append(error_type.__name__)
        raise error_type(PRIVATE)

    with monkeypatch.context() as patch:
        if stage in ("reader", "writer"):
            begin = store.begin

            async def begin_or_fail(ctx, write=True):
                if write == (stage == "writer"):
                    await fail()
                return await begin(ctx, write)

            patch.setattr(store, "begin", begin_or_fail)
        elif stage == "commit":
            commit = SQLUnit.commit

            async def commit_or_fail(unit):
                if unit.scope.write:
                    await unit.rollback()
                    await fail()
                await commit(unit)

            patch.setattr(SQLUnit, "commit", commit_or_fail)
        else:
            owner, method = {
                "engine": (BuiltinEngine, "decide"),
                "evaluation": (service, "_evaluate"),
                "audit": (AuditChain, "append"),
                "outbox": (EventQueue, "append"),
            }[stage]
            patch.setattr(owner, method, fail)
        with pytest.raises(PolicyDenied) as refused:
            await service.enforce(world.ctx, "admin.inspect", world.tenant)

    assert injected == [error_type.__name__]
    assert_public_refusal(refused.value)
    telemetry.log.assert_awaited_once()
    ctx, point = telemetry.log.await_args.args
    assert ctx is world.ctx
    assert (point.name, point.time, point.value) == (SIGNAL, clock.now(), None)
    assert_failure_attributes(
        point.attributes.unpack(),
        phase,
        error_type.__name__,
        world.ctx.request_id,
        last_phase="commit" if stage == "engine" else phase,
    )
    assert PRIVATE not in point.model_dump_json()
    assert await world.chain() == before + int(stage == "engine")
    if stage == "engine":
        decision, audit, _ = await world.evidence(refused.value.decision)
        assert decision.effect == audit.outcome == "deny"


async def test_permit_and_policy_denial_commit_without_failure_signals(world):
    clock = world.database.clock
    telemetry = create_autospec(Telemetry, instance=True, spec_set=True)
    service = Enforcement(
        world.database.store, clock, lambda: BuiltinEngine(clock), telemetry=telemetry
    )
    before = await world.chain()
    permit = await service.enforce(world.ctx, "admin.inspect", world.tenant)
    decision, audit, _ = await world.evidence(permit.id)
    assert permit == decision and audit.details.unpack()["decision_digest"] == permit.digest
    assert permit.effect == audit.outcome == audit.details.unpack()["raw_effect"] == "permit"
    with pytest.raises(PolicyDenied) as refused:
        await service.enforce(world.ctx, "read", world.tenant)
    assert_public_refusal(refused.value)
    denial, audit, _ = await world.evidence(refused.value.decision)
    assert denial.effect == audit.outcome == audit.details.unpack()["raw_effect"] == "deny"
    assert await world.chain() == before + 2
    telemetry.log.assert_not_awaited()


async def test_default_operator_log_names_commit_failure_without_private_data(
    world, monkeypatch, caplog
):
    commit = SQLUnit.commit

    async def fail_write(unit):
        if unit.scope.write:
            await unit.rollback()
            raise OSError(PRIVATE)
        await commit(unit)

    monkeypatch.setattr(SQLUnit, "commit", fail_write)
    with pytest.raises(PolicyDenied) as refused:
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    (record,) = [record for record in caplog.records if SIGNAL in record.getMessage()]
    assert_failure_attributes(
        json.loads(record.getMessage())["attributes"], "commit", "OSError", world.ctx.request_id
    )
    assert record.exc_info is None and record.stack_info is None
    assert PRIVATE not in caplog.text and world.ctx.tenant not in record.getMessage()
    assert_public_refusal(refused.value)


async def test_expiry_after_durable_commit_logs_timeout_and_withholds_permit(world, monkeypatch):
    commit = SQLUnit.commit
    checkpoint = enforcement.checkpoint
    committed = False

    async def observe_commit(unit):
        nonlocal committed
        await commit(unit)
        if unit.scope.write:
            committed = True

    async def expire_after_commit(deadline):
        await checkpoint(float("-inf") if committed else deadline)

    telemetry = create_autospec(Telemetry, instance=True, spec_set=True)
    world.service.telemetry = telemetry
    before = await world.chain()
    with monkeypatch.context() as patch:
        patch.setattr(SQLUnit, "commit", observe_commit)
        patch.setattr(enforcement, "checkpoint", expire_after_commit)
        with pytest.raises(PolicyDenied) as refused:
            await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    assert_public_refusal(refused.value)
    telemetry.log.assert_awaited_once()
    _, point = telemetry.log.await_args.args
    assert_failure_attributes(
        point.attributes.unpack(), "commit", "TimeoutError", world.ctx.request_id
    )
    decision, audit, _ = await world.evidence(refused.value.decision)
    assert committed and decision.effect == audit.outcome == "permit"
    assert await world.chain() == before + 1


@pytest.mark.parametrize("fault", ["exception", "cancelled-export", "stalled-export"])
async def test_exporter_failure_preserves_refusal_and_deadline(world, monkeypatch, fault, caplog):
    telemetry = create_autospec(Telemetry, instance=True, spec_set=True)

    async def unavailable(context, point):
        if fault == "stalled-export":
            await anyio.sleep_forever()
        if fault == "cancelled-export":
            raise asyncio.CancelledError(PRIVATE)
        raise ValueError(PRIVATE)

    telemetry.log.side_effect = unavailable
    clock = world.database.clock
    service = Enforcement(
        world.database.store, clock, lambda: BuiltinEngine(clock), telemetry=telemetry, timeout=0.1
    )
    loop = asyncio.get_running_loop()
    real_time = loop.time

    async def fail(*args, **kwargs):
        # Let the exporter deadline and the outer guard run from the injected failure.
        start = real_time()
        timing.setattr(loop, "time", lambda: real_time() - start)
        raise OSError(PRIVATE)

    monkeypatch.setattr(service.store, "begin", fail)
    with monkeypatch.context() as timing:
        # A pause at the initial checkpoint must not replace the reader's OSError.
        # All timers and the 2 s guard start at begin. A stall before it hits the 60 s watchdog.
        timing.setattr(loop, "time", lambda: 0.0)
        with anyio.fail_after(2), pytest.raises(PolicyDenied) as refused:
            await service.enforce(world.ctx, "admin.inspect", world.tenant)
    assert_public_refusal(refused.value)
    telemetry.log.assert_awaited_once()
    (record,) = [record for record in caplog.records if SIGNAL in record.getMessage()]
    assert_failure_attributes(
        json.loads(record.getMessage())["attributes"], "reader", "OSError", world.ctx.request_id
    )
    assert PRIVATE not in caplog.text and record.exc_info is None


async def test_caller_cancelled_during_the_failure_export_receives_the_cancellation(
    world, monkeypatch, caplog
):
    """F-6.1: cancelling the caller while the failure signal is exported cancels the caller.

    The bounded export must tell the caller's cancellation from an exporter that cancels
    itself: the first propagates, with no refusal and no fallback log in its place.
    """
    telemetry = create_autospec(Telemetry, instance=True, spec_set=True)
    entered = anyio.Event()
    finished = []

    async def hanging(context, point):
        entered.set()
        try:
            await anyio.sleep_forever()
        finally:
            finished.append(True)

    telemetry.log.side_effect = hanging
    clock = world.database.clock
    service = Enforcement(
        world.database.store, clock, lambda: BuiltinEngine(clock), telemetry=telemetry, timeout=0.5
    )

    async def fail(*args, **kwargs):
        raise OSError(PRIVATE)

    monkeypatch.setattr(service.store, "begin", fail)
    outcome: list[type[BaseException] | None] = []

    async def call():
        try:
            await service.enforce(world.ctx, "admin.inspect", world.tenant)
        except BaseException as exc:
            outcome.append(type(exc))
            raise
        outcome.append(None)

    with anyio.fail_after(2):
        async with anyio.create_task_group() as group:
            group.start_soon(call)
            await entered.wait()
            group.cancel_scope.cancel()
    assert outcome == [anyio.get_cancelled_exc_class()]
    telemetry.log.assert_awaited_once()
    assert finished == [True]
    assert not [record for record in caplog.records if SIGNAL in record.getMessage()]
    assert not asyncio.current_task().cancelling()
