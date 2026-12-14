import asyncio
import json
from collections import Counter
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import create_autospec

import anyio
import pytest

from eaief.kernel.clock import ControllableClock
from eaief.kernel.errors import CommitOutcomeUnknown, OperationTimeout
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PolicyRequest
from eaief.model.policy import epoch, policy_decision
from eaief.ports import SecurityStore, SecurityUnit, Telemetry, transaction
from eaief.ports.security import SecurityState
from eaief.services.policy import Enforcement, default_bundle, enforcement
from tests.policy.examples import permit
from tests.storage.examples import context

pytestmark = [pytest.mark.anyio, pytest.mark.resilience]
SIGNAL = "eaief.policy.change.timeout"
DETAIL = "The administrative deadline expired."
PHASES = (
    "authorization",
    "writer",
    "authority",
    "retry_authority",
    "binding",
    "retry_binding",
    "request_lookup",
    "savepoint",
    "operation",
    "staged_evaluation",
    "savepoint_exit",
    "request_record",
    "audit",
    "commit",
)
TICK = 0.125


class ScriptedLoopClock:
    """Use a zero origin so each scripted tick and deadline is exactly representable."""

    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.now = 0.0
        patch.setattr(asyncio.get_running_loop(), "time", lambda: self.now)


async def expire_at(monkeypatch, target, telemetry, *, finish_late=False):
    """A stale epoch, then a stale identity, then a valid writer. Only the chosen call stalls."""
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    store = create_autospec(SecurityStore, instance=True)
    unit = create_autospec(SecurityUnit, instance=True)
    state = create_autospec(SecurityState, instance=True)
    service = Enforcement(store, clock, lambda: None, telemetry=telemetry)
    ctx = context(service.ids.new("ten"), service.ids.new("pri"))
    tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
    arguments = JsonObject({"policy": "synthetic private content"})
    request = PolicyRequest(action="admin.role.set", resource=tenant, attributes=arguments)
    decision = policy_decision(clock, service.ids, ctx, request, epoch(default_bundle()), "permit")
    staged = enforcement.Evaluation(decision, decision, ())
    visits = []

    async def visit(stage):
        visits.append(stage)
        if stage == target:
            loop_clock.now = deadline
            if not finish_late:
                await anyio.sleep_forever()
        else:
            loop_clock.now += TICK

    def step(stage, result=None):
        async def work(*args, **kwargs):
            await visit(stage)
            return result

        return work

    async def authority(*args):
        await visit("authority")
        address = None if visits.count("authorization") == 1 else decision.policy_epoch
        return enforcement.Authority(address, ctx, "current")

    async def read(namespace, key):
        if namespace == "identity-decision":
            await visit("binding")
            return JsonObject(
                {"binding": "old" if visits.count("authorization") == 2 else "current"}
            )
        assert namespace == "administrative-request"
        await visit("request_lookup")

    async def commit():
        phase = {1: "retry_authority", 2: "retry_binding"}.get(
            visits.count("authorization"), "commit"
        )
        await visit(phase)

    @asynccontextmanager
    async def savepoint():
        await visit("savepoint")
        yield
        await visit("savepoint_exit")

    store.begin.side_effect = step("writer", unit)
    unit.security.return_value = state
    unit.savepoint.side_effect = savepoint
    unit.commit.side_effect = commit
    state.get.side_effect = read
    state.put.side_effect = step("request_record")
    with monkeypatch.context() as patch:
        loop_clock = ScriptedLoopClock(patch)
        deadline = loop_clock.now + service.timeout
        patch.setattr(service, "enforce", step("authorization", decision))
        patch.setattr(enforcement, "authority", authority)
        patch.setattr(service, "_evaluate_staged", step("staged_evaluation", staged))
        patch.setattr(service, "change_record", step("audit"))
        with pytest.raises(
            CommitOutcomeUnknown if target == "commit" else OperationTimeout
        ) as caught:
            await service.change(
                ctx, request.action, tenant, arguments, step("operation", arguments)
            )
    return visits, caught.value, service.timeout


def assert_timeout(error, phase=None):
    expected = (
        CommitOutcomeUnknown("The outcome is unknown. Repeat the same request.")
        if phase == "commit"
        else OperationTimeout(DETAIL)
    )
    assert type(error) is type(expected)
    assert error.args == expected.args
    assert error.problem_details() == expected.problem_details()
    (note,) = error.__notes__
    name, payload = note.split(" ", 1)
    assert name == SIGNAL
    return json.loads(payload)


@pytest.mark.parametrize("phase", PHASES)
async def test_expiry_reports_reached_phase_elapsed_and_retries(monkeypatch, phase):
    telemetry = create_autospec(Telemetry, instance=True)
    visits, error, budget = await expire_at(monkeypatch, phase, telemetry)
    assert visits[-1] == phase
    completed = Counter(visits[:-1])
    expected = {stage: count * TICK for stage, count in completed.items()}
    expected[phase] = expected.get(phase, 0) + budget - len(visits[:-1]) * TICK
    telemetry.log.assert_awaited_once()
    context_arg, point = telemetry.log.await_args.args
    assert context_arg is None and point.name == SIGNAL
    timings = point.attributes.unpack()["storage_elapsed_seconds"]
    assert set(timings) <= {"commit_entry"} and all(v >= 0 for v in timings.values())
    assert (
        point.attributes.unpack()
        == assert_timeout(error, phase)
        == {
            "phase": phase,
            "elapsed_seconds": expected,
            "request_id": "request",
            "storage_elapsed_seconds": timings,
            "retries": visits.count("retry_authority") + visits.count("retry_binding"),
            "exception_type": "TimeoutError",
        }
    )


@pytest.mark.parametrize("late_phase", ["savepoint_exit", "commit"])
async def test_late_completion_withholds_result_and_keeps_expired_phase(monkeypatch, late_phase):
    telemetry = create_autospec(Telemetry, instance=True)
    visits, error, budget = await expire_at(monkeypatch, late_phase, telemetry, finish_late=True)
    diagnostic = assert_timeout(error, late_phase)
    # A savepoint exit that spent the final budget rolls back before commit.
    assert ("commit" in visits) == (late_phase == "commit") and diagnostic["phase"] == late_phase
    assert sum(diagnostic["elapsed_seconds"].values()) == budget
    assert diagnostic["retries"] == 2


@pytest.mark.parametrize(
    "fault", ["exception", "cancelled-future", "self-cancelled", "stalled", "shielded-stall"]
)
async def test_exporter_fault_preserves_timeout_and_budget(monkeypatch, caplog, fault):
    telemetry = create_autospec(Telemetry, instance=True)
    export_budgets = []
    finished = []

    async def unavailable(ctx, point):
        export_budgets.append(anyio.current_effective_deadline() - anyio.current_time())
        try:
            if fault in ("stalled", "shielded-stall"):
                with anyio.CancelScope(shield=fault == "shielded-stall"):
                    await anyio.sleep_forever()
            if fault == "cancelled-future":
                future = asyncio.get_running_loop().create_future()
                future.cancel()
                await future
            if fault == "self-cancelled":
                asyncio.current_task().cancel()
                await anyio.lowlevel.checkpoint()
            raise RuntimeError("private exporter detail")
        finally:
            finished.append(True)

    telemetry.log.side_effect = unavailable
    _, error, _ = await expire_at(monkeypatch, "operation", telemetry)
    assert len(export_budgets) == 1 and export_budgets[0] <= 0
    assert finished == [True] and not asyncio.current_task().cancelling()
    (warning,) = [r for r in caplog.records if SIGNAL in r.getMessage()]
    assert json.loads(warning.getMessage())["attributes"] == assert_timeout(error)
    assert warning.exc_info is None and warning.stack_info is None
    assert "private exporter detail" not in caplog.text


async def test_default_warning_matches_pytest_note(monkeypatch, caplog):
    _, error, _ = await expire_at(monkeypatch, "audit", None)
    (warning,) = [r for r in caplog.records if SIGNAL in r.getMessage()]
    assert json.loads(warning.getMessage())["attributes"] == assert_timeout(error)
    assert warning.exc_info is None and warning.stack_info is None


async def test_early_native_timeout_limits_export_to_remaining_budget(world, monkeypatch, caplog):
    remaining = []
    telemetry = create_autospec(Telemetry, instance=True)
    world.service.telemetry = telemetry

    async def expire(unit):
        await (await unit.security()).put("example", "staged", JsonObject({"ready": True}))
        loop_clock.now += 3
        raise TimeoutError("private driver detail")

    async def stalled(ctx, point):
        remaining.append(anyio.current_effective_deadline() - loop_clock.now)
        loop_clock.now = deadline
        await anyio.sleep_forever()

    telemetry.log.side_effect = stalled
    with monkeypatch.context() as patch:
        loop_clock = ScriptedLoopClock(patch)
        deadline = loop_clock.now + world.service.timeout
        with pytest.raises(OperationTimeout) as caught:
            await world.service.change(
                world.request(), "admin.role.set", world.tenant, JsonObject({}), expire
            )
    diagnostic = assert_timeout(caught.value)
    assert diagnostic["phase"] == "operation" and diagnostic["elapsed_seconds"]["operation"] == 3
    assert remaining == [world.service.timeout - 3]
    (warning,) = [r for r in caplog.records if SIGNAL in r.getMessage()]
    assert json.loads(warning.getMessage())["attributes"] == diagnostic
    assert "private driver detail" not in caplog.text
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await unit.security()).get("example", "staged") is None
    assert await world.policies.activate(
        world.request(), world.tenant, epoch(default_bundle())
    ) == epoch(default_bundle())


async def test_activation_commits_and_emits_no_failure_signal(world, caplog):
    telemetry = create_autospec(Telemetry, instance=True)
    world.service.telemetry = telemetry
    before = await world.chain()
    address = await world.install(permit("*"))
    assert await world.chain() == before + 4
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await enforcement.active_address(await unit.security()) == address
    decision = await world.service.enforce(world.ctx, "read", world.tenant)
    assert decision.effect == "permit" and decision.policy_epoch == address
    telemetry.log.assert_not_awaited()
    assert SIGNAL not in caplog.text


@pytest.mark.parametrize("failure", [asyncio.CancelledError, OperationTimeout])
async def test_caller_cancellation_and_nested_problem_pass_through(world, failure):
    telemetry = create_autospec(Telemetry, instance=True)
    world.service.telemetry = telemetry
    original = failure("synthetic collaborator detail")

    async def interrupt(unit):
        raise original

    with pytest.raises(failure) as result:
        await world.service.change(
            world.request(), "admin.role.set", world.tenant, JsonObject({}), interrupt
        )
    assert result.value is original and not getattr(original, "__notes__", [])
    telemetry.log.assert_not_awaited()
