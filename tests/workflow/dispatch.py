"""Restart a real RUN-16 action against the same durable instrument."""

import json
import signal
from dataclasses import asdict, replace
from datetime import timedelta
from pathlib import Path

import pytest

from eaief.kernel.context import ControlMode
from eaief.kernel.refs import Ref
from eaief.model import Capability, Execution, StageCheckpoint
from eaief.ports.workflow import Invocation
from eaief.services.capabilities import CapabilityRegistry
from eaief.services.execution import ExecutionBroker
from eaief.services.execution.journal import Point
from eaief.services.planning import IntentAdmission, Planning
from eaief.services.policy.risk import RISK
from eaief.services.task_actions import ActionSettings, ActionSteps
from tests.acceptance.test_s4_actions import KEY, Crash
from tests.integration.test_execution_recovery import reconcile, restart
from tests.oracles.actions import assess
from tests.oracles.workflow_history import action_stages, completed_history
from tests.simulators.actions import Instrument, SimulatedTool
from tests.simulators.actions.scenario import instrument_route
from tests.simulators.actions.worker import fixture_document
from tests.storage.examples import Examples
from tests.workflow.action_checks import approve, resume
from tests.workflow.examples import rows


def action_settings(policy, ctx, data, after_commit):
    """Rebind the configured capability to the original durable instrument."""
    cap = Capability.model_validate_json(json.dumps(data["capability"]))
    address = Ref("capability", cap.id, cap.revision, cap.tenant)
    instrument = Instrument(
        Path(data["instrument"]), Ref(**data["evidence"]), Examples(policy.clock, ctx)
    )
    registry = CapabilityRegistry(
        policy, {}, configured={Ref(**data["adapter"]): SimulatedTool(cap, instrument)}
    )
    broker = ExecutionBroker(
        IntentAdmission(Planning(registry)),
        {(address, Ref(**data["target"])): instrument_route(Ref(**data["destination"]))},
        secrets={},
        after_commit=after_commit,
    )
    return ActionSettings(
        broker,
        Ref(**data["planner"]),
        Ref(**data["profile"]),
        "internal",
        "single",
        dict.fromkeys(RISK, ControlMode.EAIEF_CONTROLLED),
        "block",
        "replan",
        1,
    )


async def dispatch(policy, access, lease, data, stop):
    """Resolve the stage's immutable inputs again under the original fence."""
    from eaief.model import RequestExecution, Task, WorkflowRun
    from eaief.ports import transaction
    from eaief.ports.workflow_storage import workflow_data

    run = lease.resource
    service = access.coordinators[0]
    async with transaction(access.store, service, write=False) as unit:
        head = await (await workflow_data(unit)).head(run)
        position = await (await unit.repository(WorkflowRun)).get(head)
        task = await (await unit.repository(Task)).get(position.task)
        request = await (await unit.repository(RequestExecution)).get(Ref(**data["request"]))
        admission = await (await unit.repository(StageCheckpoint)).get(Ref(**data["admission"]))
    ctx = await access.requester(run, lease, position, data["key"])
    assert task.state == "executing" and admission.run == run
    assert admission.stage == admission.next_stage == "RUN-15"
    settings = action_settings(policy, ctx, data, lambda point: stop(point.value, run))
    stage = ActionSteps(access, settings)
    package = Ref(**data["package"]) if data["package"] else None
    await stage.execute(
        Invocation(ctx, task, position, lease, data["iteration"]), request, admission, package
    )
    raise AssertionError("Submission did not reach the kill point.")


async def interrupted_submission(w, ctx, tasks, op, command, s, sent):
    from eaief import Engine
    from eaief.services.requirements.store import reference
    from tests.integration.test_workflow_processes import workers

    await tasks.run(ctx, command)
    await approve(w, s)
    point = Point.SUBMIT_OBSERVED.value
    entered = []

    async def child(item, request, admission, package=None):
        data = await fixture_document(w, s)
        data.update(
            planner=asdict(s.options.planner),
            profile=asdict(s.options.profile),
            request=asdict(reference(request)),
            admission=asdict(reference(admission)),
            package=asdict(package) if package else None,
            key=item.context.request_id,
            iteration=item.iteration,
        )
        result = await workers(
            w, tasks.access.coordinators[0], op.run, point, item.lease, dispatch=data
        )
        assert result == [(-signal.SIGKILL, point)]
        entered.append(point)
        # The stage worker died. The caller must not publish a checkpoint.
        raise Crash

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tasks.actions, "execute", child)
        with pytest.raises(Crash):
            await tasks.resume(ctx, resume(w, op))
    assert entered == [point] and len(sent) == 1
    assert (await tasks.read(ctx, op.task)).task.state == "executing"
    assert not any(m.stage == "RUN-16" for m in await rows(w, StageCheckpoint))
    (original,) = await rows(w, Execution)
    assert s.instrument.effect_count(original.id) == 1
    w.database.clock.advance(timedelta(seconds=61))
    fresh = restart(s)
    reconciled = await fresh.reconcile(w.request(), reconcile(s, original), replay=False)
    assert reconciled.state == "verified" and reconciled.id == original.id
    observed = (
        s.instrument.calls(original.id).count(("submit",)),
        s.instrument.effect_count(original.id),
    )
    assert observed == (1, 1), observed
    config = replace(tasks.config, actions=replace(s.options, broker=fresh))
    replacement = Engine(config)
    result = await replacement.tasks.resume(ctx, resume(w, op))
    saved, task, _, _ = await completed_history(w.database.store, ctx, op.run, action_stages(True))
    assert saved == result and task.outcome == "released" and len(sent) == 2
    assert s.instrument.calls(original.id).count(("submit",)) == 1
    assert s.instrument.effect_count(original.id) == 1
    await assess(w.database.store, w.ctx, s.instrument.path, KEY["crash"], original.id)
    await replacement.close()
