"""Use the S4 scripts at the last two boundaries between RUN-16 and the simulator."""

from dataclasses import asdict, replace
from datetime import timedelta

from eaief.model import Execution, Plan
from tests.acceptance.test_s4_actions import KEY
from tests.oracles.actions import assess, external
from tests.oracles.workflow import stopped_action
from tests.policy.examples import permit
from tests.storage.examples import changed
from tests.workflow.action_checks import approve, resume, revoke
from tests.workflow.examples import rows


async def supersede(w, s):
    (plan,) = await rows(w, Plan)
    successor = changed(plan, revision=2, previous=asdict(s.case.ref("plan", plan)))
    await s.case.planning.propose(w.request(), s.case.proposed(successor))


async def change_authority(w, s, vote):
    step = s.script["stop"]
    target = s.route.destination.id
    if step == "revoke":
        await revoke(w, s, vote)
    elif step == "expiry at submission":
        w.database.clock.advance(timedelta(seconds=6))
    elif step == "successor":
        await supersede(w, s)
    elif step == "policy":
        await w.install(
            *s.rules[:-1], s.rules[-1] | {"id": "replacement"}, destinations={target: "internal"}
        )
    elif step == "deny":
        await w.install(
            permit("*"),
            {"id": "closed", "action": "tool.submit", "effect": "forbid"},
            destinations={target: "internal"},
        )
    elif step == "egress":
        await w.install(*s.rules, destinations={target: "public"})
    elif step == "budget":
        charge = type(s.route.charge)(dimension="calls", value=101, unit="calls")
        s.broker.routes[s.case.cap, s.intent.target] = replace(s.route, charge=charge)
    elif step == "descriptor":
        tool = s.case.registry.tool(s.case.ref("adapter", s.case.manifest))
        tool.capability = changed(tool.capability, effect="none")
    else:
        raise AssertionError(step)


async def submission(w, ctx, tasks, op, command, s, sent):
    await tasks.run(ctx, command)
    assert (await tasks.read(ctx, op.task)).task.state == "awaiting_approval"
    vote = await approve(w, s)
    if s.key == "expired authority":
        # Enter RUN-16 with five seconds left on the approval. Its fresh
        # workflow lease is still valid when the approval expires.
        w.database.clock.advance(timedelta(seconds=115))
    submit = s.broker.submit
    entered = []

    async def interrupt(caller, target, approval):
        (pending,) = await rows(w, Execution)
        assert pending.state == "queued" and pending.id == target.id
        entered.append(target.id)
        await change_authority(w, s, vote)
        return await submit(caller, target, approval)

    s.broker.submit = interrupt
    await tasks.resume(ctx, resume(w, op))
    (execution,) = await rows(w, Execution)
    assert entered == [execution.id] and execution.state == "failed_pre_submit"
    view = await tasks.read(ctx, op.task)
    assert view.task.state == "blocked" and view.task.outcome is None
    assert len(sent) == 1 and external(s.instrument.path) == ([], [])
    await stopped_action(w.database.store, w.ctx, view, "failed_pre_submit")
    from tests.oracles.workflow_history import action_stages, suspended_history

    path = action_stages(True)
    await suspended_history(
        w.database.store, ctx, view, path[: path.index("RUN-18")], [("approval", "answered")]
    )
    await assess(w.database.store, w.ctx, s.instrument.path, KEY[s.key], execution.id)
