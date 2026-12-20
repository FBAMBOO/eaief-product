"""Public workflow behaviour kit. Hosts supply isolated tasks and a controllable clock."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, Lease, Operation, Task, WorkflowSignal, WorkflowTimer
from eaief.ports.adapters import WorkflowEngine
from eaief.ports.testing import workflow_engine_kit


@dataclass(frozen=True)
class Example:
    """Two initial tasks, each with a timed pause, a second step and a final step.

    The first step waits for a named signal with the checkpoint ID as its only argument.
    The host observes actual stage entries and reads timers and receipts from durable storage.
    Expire advances the test clock past both the lease and the wait, within the task limit.
    The stranger is another principal of the same tenant under the same policy as the context.
    """

    context: RequestContext
    first: Task
    second: Task
    signal_name: str
    acquire: Callable[[Ref, str], Awaitable[Lease]]
    restart: Callable[[], WorkflowEngine]
    expire: Callable[[], None]
    entries: Callable[[], tuple[str, ...]]
    expected: tuple[str, str, str]
    timer: Callable[[Ref], Awaitable[WorkflowTimer]]
    receipts: Callable[[Ref], Awaitable[int]]
    stranger: RequestContext


def _require(condition: bool, detail: str) -> None:
    if not condition:
        raise InvalidValue(detail)


async def _reject(call: Awaitable[object]) -> None:
    try:
        await call
    except (StorageConflict, InvalidValue):
        return
    raise InvalidValue("An invalid workflow request was accepted.")


async def _refuse(call: Awaitable[object]) -> None:
    try:
        await call
    except (PolicyDenied, MissingRecord):
        return
    raise InvalidValue("Another principal reached the run.")


async def check_behaviour(adapter: WorkflowEngine, example: Example) -> None:
    """Check observable delivery independently of the adapter's cursor and checkpoint logic."""
    workflow_engine_kit.check_surface(adapter)
    ex = example
    ctx = ex.context
    op = await adapter.start(ctx, ex.first, "initial")
    _require(op == await adapter.start(ctx, ex.first, "initial"), "Start did not replay.")
    await _reject(adapter.start(ctx, ex.second, "initial"))
    run = op.run
    if run is None:
        raise InvalidValue("Start did not return a run.")
    _require(await adapter.query(ctx, run) == op and op.status == "pending", "Run is not visible.")
    stale = await ex.acquire(run, "expired")
    ex.expire()
    live = await ex.acquire(run, "current")
    await _reject(adapter.resume(ctx, run, stale))
    _require(not ex.entries(), "A stale worker entered a step.")
    results = await asyncio.gather(
        adapter.resume(ctx, run, live), adapter.resume(ctx, run, live), return_exceptions=True
    )
    accepted = [item for item in results if isinstance(item, Operation)]
    _require(
        len(accepted) == 1
        and sum(isinstance(item, StorageConflict) for item in results) == 1
        and ex.entries() == ex.expected[:1],
        "Competing workers did not execute one step.",
    )
    _require(await adapter.query(ctx, run) == accepted[0], "Query lost a suspended operation.")
    timer = await ex.timer(run)

    def signal(name: str, key: str, step: str) -> WorkflowSignal:
        return WorkflowSignal(name=name, idempotency_key=key, arguments=JsonObject({"step": step}))

    wake = signal(ex.signal_name, "wake", timer.target.id)
    # Only the run's principal may read or wake it; nothing changes for the owner.
    await _refuse(adapter.query(ex.stranger, run))
    await _refuse(adapter.signal(ex.stranger, run, wake))
    _require(
        await adapter.query(ctx, run) == accepted[0]
        and await ex.receipts(run) == 0
        and (await ex.timer(run)) == timer,
        "Another principal changed the run.",
    )
    await _reject(adapter.signal(ctx, run, signal("unknown", "other", timer.target.id)))
    await _reject(adapter.signal(ctx, run, signal(ex.signal_name, "wrong", "another")))
    await adapter.signal(ctx, run, wake)
    await adapter.signal(ctx, run, wake)
    await _reject(adapter.signal(ctx, run, signal(ex.signal_name, "wake", "changed")))
    _require(
        await ex.receipts(run) == 1 and (await ex.timer(run)).state == "cancelled",
        "Signal did not close exactly one step.",
    )
    resumed = ex.restart()
    for _ in range(2):
        op = await resumed.resume(ctx, run, await ex.acquire(run, "resumed"))
    _require(
        ex.entries() == ex.expected
        and op.status == "completed"
        and await resumed.query(ctx, run) == op,
        "Restart skipped or repeated a completed step.",
    )
    await _reject(resumed.signal(ctx, run, signal(ex.signal_name, "closed", timer.target.id)))
    await _reject(resumed.cancel(ctx, run, "Stop"))
    other = (await resumed.start(ctx, ex.second, "timer")).run
    if other is None:
        raise InvalidValue("Missing second run.")
    await resumed.resume(ctx, other, await ex.acquire(other, "pause"))
    pending = await ex.timer(other)
    _require(pending.state == "pending", "Timer was not armed.")
    # Only the run's principal may cancel it; the waiting run and its timer stay as they were.
    before = await resumed.query(ctx, other)
    await _refuse(resumed.cancel(ex.stranger, other, "Stop"))
    _require(
        await resumed.query(ctx, other) == before and await ex.timer(other) == pending,
        "Another principal cancelled the run.",
    )
    ex.expire()
    recovered = ex.restart()
    await _reject(recovered.signal(ctx, other, signal(ex.signal_name, "late", pending.target.id)))
    for _ in range(2):
        await recovered.resume(ctx, other, await ex.acquire(other, "restart"))
    fired = await ex.timer(other)
    _require(
        fired.id == pending.id
        and fired.state == "fired"
        and fired.revision == 2
        and ex.entries() == ex.expected * 2
        and await ex.receipts(other) == 0
        and (await recovered.query(ctx, other)).status == "completed",
        "A timer was lost or applied twice.",
    )
