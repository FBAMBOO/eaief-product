"""The decision's own phase times and their contribution to an administrative deadline."""

import asyncio
import json
from contextlib import contextmanager

import pytest

from eaief.adapters.storage import SQLUnit
from eaief.adapters.storage.security import SQLSecurity
from eaief.kernel.errors import OperationTimeout, PolicyDenied
from eaief.model import JsonObject
from eaief.ports import transaction
from tests.policy.examples import permit
from tests.resilience.test_admin_deadline_diagnostics import ScriptedLoopClock
from tests.resilience.test_policy_failure_telemetry import assert_public_refusal

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.resilience,
    pytest.mark.case("enforcement-phase-times"),
]

FAILURE = "eaief.policy.enforcement.failure"
TIMEOUT = "eaief.policy.change.timeout"
DECISION_PHASES = ("reader", "evaluation", "writer", "record", "commit")


def signals(caplog, name):
    points = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "eaief.telemetry"
    ]
    return [p["attributes"] for p in points if p["name"] == name]


@contextmanager
def delay_phase(world, monkeypatch, phase, *, inside_change=False):
    """Suspend at the chosen boundary and let the existing AnyIO budget expire."""
    service = world.service
    with monkeypatch.context() as patch:
        clock = ScriptedLoopClock(patch)
        delay = service.timeout
        if inside_change:
            # The outer budget expires one tick before the decision's own budget.
            enforce = service.enforce

            async def authorize(*args, **kwargs):
                clock.now += 1
                return await enforce(*args, **kwargs)

            patch.setattr(service, "enforce", authorize)
            delay -= 1

        async def suspend(*args, **kwargs):
            clock.now += delay
            await asyncio.Future()

        if phase == "commit":
            commit = SQLUnit.commit

            async def delayed_write_commit(unit):
                await commit(unit)
                if unit.scope.write:
                    await suspend()

            patch.setattr(SQLUnit, "commit", delayed_write_commit)
        else:
            patch.setattr(service, {"evaluation": "_evaluate", "record": "record"}[phase], suspend)
        yield delay


@pytest.mark.ac("T1")
@pytest.mark.parametrize("phase", ["evaluation", "record", "commit"])
async def test_decision_expiry_times_each_reached_phase(world, monkeypatch, caplog, phase):
    await world.install(permit("type.read"))
    with delay_phase(world, monkeypatch, phase) as delay, pytest.raises(PolicyDenied) as refused:
        await world.service.enforce(world.request(), "type.read", world.tenant)

    assert_public_refusal(refused.value)
    (raw,) = signals(caplog, FAILURE)
    assert (raw["phase"], raw["exception_type"]) == (phase, "TimeoutError")
    reached = DECISION_PHASES[: DECISION_PHASES.index(phase) + 1]
    times = raw["elapsed_seconds"]
    assert set(times) == set(reached) and all(t >= 0 for t in times.values())
    assert times[phase] >= delay


@pytest.mark.ac("T1")
async def test_timely_decision_delivers_its_audited_permit(world, caplog):
    epoch = await world.install(permit("type.read"))
    decision = await world.service.enforce(world.request(), "type.read", world.tenant)
    stored, audit, _ = await world.evidence(decision.id)
    assert stored == decision and audit.details.unpack()["decision_digest"] == decision.digest
    assert (decision.effect, decision.action, decision.resource, decision.policy_epoch) == (
        "permit",
        "type.read",
        world.tenant,
        epoch,
    )
    assert signals(caplog, FAILURE) == []


@pytest.mark.ac("T2")
@pytest.mark.parametrize("phase", ["evaluation", "commit"])
async def test_change_expiry_breaks_down_its_authorization(world, monkeypatch, caplog, phase):
    with delay_phase(world, monkeypatch, phase, inside_change=True) as delay:
        with pytest.raises(OperationTimeout) as caught:
            await world.identity.set_role(world.request(), world.tenant, "archivist", True)

    assert type(caught.value) is OperationTimeout
    assert (
        caught.value.problem_details()
        == OperationTimeout("The administrative deadline expired.").problem_details()
    )
    (raw,) = signals(caplog, TIMEOUT)
    (note,) = caught.value.__notes__
    assert note.split(" ", 1)[0] == TIMEOUT and json.loads(note.split(" ", 1)[1]) == raw
    assert (raw["phase"], raw["exception_type"], raw["retries"]) == (
        "authorization",
        "TimeoutError",
        0,
    )
    assert raw["elapsed_seconds"] == {"authorization": world.service.timeout}
    inner = raw["authorization_elapsed_seconds"]
    assert set(inner) == set(DECISION_PHASES[: DECISION_PHASES.index(phase) + 1])
    assert raw["elapsed_seconds"]["authorization"] >= sum(inner.values()) >= inner[phase] >= delay
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await unit.security()).get("role", "archivist") is None


@pytest.mark.ac("T2")
async def test_timely_authorization_delivers_the_change(world, caplog):
    await world.identity.set_role(world.request(), world.tenant, "archivist", True)
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await unit.security()).get("role", "archivist") == JsonObject(
            {"enabled": True}
        )
    assert signals(caplog, TIMEOUT) == signals(caplog, FAILURE) == []


@pytest.mark.ac("T1")
async def test_retrieval_retry_accumulates_decision_phase_times(world, monkeypatch, caplog):
    await world.install(permit("retrieval.query"))
    calls = 0
    with monkeypatch.context() as patch:
        clock = ScriptedLoopClock(patch)

        async def prepare(decision):
            clock.now += 0.25

        async def publish(unit, decision):
            nonlocal calls
            calls += 1
            if calls == 1:
                return None
            raise TimeoutError

        with pytest.raises(PolicyDenied) as refused:
            await world.service.enforce(
                world.request(),
                "retrieval.query",
                world.tenant,
                store_retrieval=publish,
                prepare_retrieval=prepare,
            )
    assert_public_refusal(refused.value)
    (raw,) = signals(caplog, FAILURE)
    assert calls == 2 and raw["phase"] == "writer" and raw["exception_type"] == "TimeoutError"
    assert raw["elapsed_seconds"] == {
        "reader": 0,
        "evaluation": 0,
        "retrieval": 0.5,
        "writer": 0,
        "commit": 0,
    }


@pytest.mark.ac("T2")
async def test_change_accumulates_separate_authorizations_on_retry(world, monkeypatch, caplog):
    evaluate = world.service._evaluate
    get = SQLSecurity.get
    stale = True
    with monkeypatch.context() as patch:
        clock = ScriptedLoopClock(patch)

        async def timed(*args, **kwargs):
            clock.now += 0.25
            return await evaluate(*args, **kwargs)

        async def stale_binding_once(state, namespace, key):
            nonlocal stale
            if namespace == "identity-decision" and stale:
                stale = False
                return JsonObject({"binding": "previous"})
            return await get(state, namespace, key)

        async def expire(unit):
            clock.now = world.service.timeout
            await asyncio.Future()

        patch.setattr(world.service, "_evaluate", timed)
        patch.setattr(SQLSecurity, "get", stale_binding_once)
        with pytest.raises(OperationTimeout):
            await world.service.change(
                world.request(), "admin.role.set", world.tenant, JsonObject({}), expire
            )

    (raw,) = signals(caplog, TIMEOUT)
    assert (raw["phase"], raw["retries"]) == ("operation", 1)
    assert raw["elapsed_seconds"]["authorization"] == 0.5
    assert raw["authorization_elapsed_seconds"] == {
        p: 0.5 if p == "evaluation" else 0 for p in DECISION_PHASES
    }
