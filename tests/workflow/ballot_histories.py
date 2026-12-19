"""Ordinary approval histories after a wake has recorded the ballot result (rulings 201.4.1, 203.5.1).

Every history is produced through the real services only: ``tasks.run``, ``approvals.decide``,
``approvals.revoke``, ``tasks.actions.wake``, ``tasks.workflow.acquire`` and ``advance``, and the
test clock. No stored record is edited. Each history records one row per step and compares the
whole trail with the expected trail, so every cell of the table is asserted.
"""

import json
from datetime import timedelta

from eaief.kernel.canonical import digest
from eaief.kernel.errors import StorageConflict
from eaief.model import ApprovalRequest, DecideApproval, Execution, HumanStep, RevokeApproval
from tests.workflow.action_checks import resume
from tests.workflow.examples import rows


def _row(step, result, task, request, executions, human_step, outcome=None, op="running"):
    return {
        "step": step,
        "result": result,
        "task": task,
        "outcome": outcome,
        "op": op,
        "request": list(request),
        "human_step": human_step,
        "executions": executions,
    }


_RUNNING = {"returned": {"status": "running", "problem": None, "suspended": False}}
_SUSPENDED = {"returned": {"status": "running", "problem": None, "suspended": True}}
_TRUE = {"returned": True}


def _prefix(request):
    return [
        _row("votes cast", None, "awaiting_approval", request, 0, "open"),
        _row("first wake", _TRUE, "awaiting_approval", request, 0, "open"),
    ]


_CONSUMED = [
    _row("advance 1", _RUNNING, "executing", ("approved", 2), 0, "answered"),
    _row("advance 2", _RUNNING, "validating", ("consumed", 3), 1, "answered"),
]

EXPECTED = {
    "a": [
        *_prefix(("approved", 2)),
        *_CONSUMED,
        _row(
            "second wake",
            {"raised": "StorageConflict", "message": "The pending ballot changed."},
            "validating",
            ("consumed", 3),
            1,
            "answered",
        ),
        _row("stage resume", _RUNNING, "validating", ("consumed", 3), 1, "answered"),
    ],
    "b": [
        *_prefix(("approved", 2)),
        _row("clock +121 s", None, "awaiting_approval", ("approved", 2), 0, "open"),
        _row("second wake", _TRUE, "awaiting_approval", ("expired", 3), 0, "open"),
        _row("stage resume", _RUNNING, "enriching", ("expired", 3), 0, "answered"),
    ],
    "c": [
        *_prefix(("approved", 2)),
        _row("rejection after quorum", None, "awaiting_approval", ("revoked", 3), 0, "open"),
        _row("second wake", _TRUE, "awaiting_approval", ("revoked", 3), 0, "open"),
        _row("stage resume", _SUSPENDED, "blocked", ("revoked", 3), 0, "answered"),
    ],
    "d": [
        *_prefix(("approved", 2)),
        _row("approving ballot withdrawn", None, "awaiting_approval", ("revoked", 3), 0, "open"),
        _row("second wake", _TRUE, "awaiting_approval", ("revoked", 3), 0, "open"),
        _row("stage resume", _SUSPENDED, "blocked", ("revoked", 3), 0, "answered"),
    ],
    "e": [
        *_prefix(("approved", 2)),
        _row("further approving ballot", None, "awaiting_approval", ("approved", 2), 0, "open"),
        _row("second wake", _TRUE, "awaiting_approval", ("approved", 2), 0, "open"),
        _row("stage resume", _RUNNING, "executing", ("approved", 2), 0, "answered"),
    ],
    "f": [
        *_prefix(("rejected", 2)),
        _row("second wake", _TRUE, "awaiting_approval", ("rejected", 2), 0, "open"),
        _row("stage resume", _SUSPENDED, "blocked", ("rejected", 2), 0, "answered"),
    ],
    "public": [
        *_prefix(("approved", 2)),
        *_CONSUMED,
        _row(
            "public resume",
            {"returned": {"status": "completed", "problem": None}, "waiting": None},
            "completed",
            ("consumed", 3),
            1,
            "answered",
            outcome="released",
            op="completed",
        ),
    ],
}


def _summary(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, tuple):
        op, suspended = value
        return {"status": op.status, "problem": op.problem_code, "suspended": suspended}
    return {"status": value.status, "problem": value.problem_code}


async def _attempt(call):
    try:
        return {"returned": _summary(await call)}
    except StorageConflict as exc:
        return {"raised": type(exc).__name__, "message": str(exc)}


async def _request(w, target):
    (request,) = [r for r in await rows(w, ApprovalRequest) if r.id == target.id]
    return request


async def _cast(w, s, person, decision):
    (step,) = [x for x in await rows(w, HumanStep) if x.state == "open" and x.kind == "approval"]
    request = await _request(w, step.target)
    command = s.case.command(
        DecideApproval,
        request=step.target,
        binding_digest=digest(request.binding.model_dump(mode="json")),
        decision=decision,
        reason="Checked the reading.",
    )
    return await s.broker.approvals.decide(w.request(person), command)


def history(name, trail):
    """One ordinary history; ``trail`` receives one row per step."""

    async def exercise(w, ctx, tasks, op, command, s, sent):
        async def note(label, result):
            view = await tasks.read(ctx, op.task)
            (step,) = [x for x in await rows(w, HumanStep) if x.kind == "approval"]
            request = await _request(w, step.target)
            trail.append(
                _row(
                    label,
                    result,
                    view.task.state,
                    (request.state, request.revision),
                    len(await rows(w, Execution)),
                    step.state,
                    outcome=view.task.outcome,
                    op=view.operation.status,
                )
            )
            return view

        async def advance():
            lease = await tasks.workflow.acquire(op.run, w.service.ids.new("req"))
            return await tasks.workflow.advance(ctx, op.run, lease)

        await tasks.run(ctx, command)
        view = await tasks.read(ctx, op.task)
        assert view.task.state == "awaiting_approval"
        waiting = view.waiting
        wake = tasks.actions.wake
        lee, robin, sam = s.people
        first = await _cast(w, s, lee, "approved")
        await _cast(w, s, robin, "rejected" if name == "f" else "approved")
        await note("votes cast", None)
        await note("first wake", await _attempt(wake(ctx, op.run, waiting)))
        if name in ("a", "public"):
            # The ballot stage resumes and the execution consumes the request.
            await note("advance 1", await _attempt(advance()))
            await note("advance 2", await _attempt(advance()))
        elif name == "b":
            w.database.clock.advance(timedelta(seconds=121))
            await note("clock +121 s", None)
        elif name == "c":
            await _cast(w, s, sam, "rejected")
            await note("rejection after quorum", None)
        elif name == "d":
            await s.broker.approvals.revoke(
                w.request(),
                s.case.command(RevokeApproval, approval=first, reason="Withdraw authority"),
            )
            await note("approving ballot withdrawn", None)
        elif name == "e":
            await _cast(w, s, sam, "approved")
            await note("further approving ballot", None)
        if name == "public":
            # The public path after consumption: no wake is issued and nothing executes twice.
            waiting = (await tasks.read(ctx, op.task)).waiting
            result = await _attempt(tasks.run(ctx, resume(w, op)))
            await note("public resume", {**result, "waiting": waiting})
        else:
            await note("second wake", await _attempt(wake(ctx, op.run, waiting)))
            await note("stage resume", await _attempt(advance()))
        print(json.dumps({"history": name, "steps": trail}))

    return exercise
