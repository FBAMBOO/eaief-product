"""236.7 item 1: the preservation worker ends expired holds; two processes, a kill, a restart."""

import asyncio
import json
import sys
from datetime import timedelta

import anyio
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from eaief import model as m
from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage.schema import audit_entries
from eaief.kernel.errors import (
    ConfigurationError,
    MissingRecord,
    OperationTimeout,
    StorageConflict,
)
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import Holds
from eaief.services.knowledge.preservation import ExpirySettings, HoldExpiry
from eaief.services.policy import Enforcement
from tests.integration import test_knowledge_ordering as ordering
from tests.integration.test_workflow_processes import vars_from_context

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]
case = ordering.case
command = ordering.command
# The interval and the page are configuration data, read as any deployment would read them.
SETTINGS = ExpirySettings.model_validate_json(b'{"interval_seconds": 0.02, "page": 1}')


async def place(case, holds, seconds):
    w = case.w
    expires = None if seconds is None else w.database.clock.now() + timedelta(seconds=seconds)
    return await holds.place(
        w.request(),
        command(w, w.ctx, m.PlaceHold, target=case.obj, reason="Preserve.", expires_at=expires),
    )


async def revisions(w, key):
    async with transaction(w.database.store, w.ctx, False) as unit:
        return await (await unit.repository(m.Hold)).history(key.id)


async def endings(w):
    async with transaction(w.database.store, w.ctx, False) as unit:
        rows = [
            json.loads(v)
            for v in await unit.scope.db.scalars(
                select(audit_entries.c.wire).filter_by(tenant=w.ctx.tenant)
            )
        ]
    return sorted(r["details"]["ended"]["id"] for r in rows if "ended" in r.get("details", {}))


def restarted(w):
    """A fresh policy engine and holds service over the same store: no process memory."""
    policy = Enforcement(
        w.database.store, w.database.clock, lambda: BuiltinEngine(w.database.clock)
    )
    return Holds(policy, maintenance=w.ctx.principal)


async def processes(w, count, point=None, settings=SETTINGS):
    db = w.database
    schema = None
    if db.name == "postgres":
        async with db.store.engine.connect() as connection:
            schema = (await connection.exec_driver_sql("SELECT current_schema()")).scalar_one()
    data = {
        "maintenance": vars_from_context(w.ctx),
        "now": db.clock.now().isoformat(),
        "point": point,
        "schema": schema,
        "settings": settings.model_dump(mode="json"),
        "url": db.store.engine.url.render_as_string(hide_password=False),
    }
    children = []
    try:
        for _ in range(count):
            p = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "tests.knowledge.expiry_worker",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
            )
            children.append(p)
            p.stdin.write(json.dumps(data).encode() + b"\n")
        for p in children:
            assert await p.stdout.readline() == b"ready\n"
        with anyio.fail_after(120):
            outputs = await asyncio.gather(*(p.communicate(b"go\n") for p in children))
        return [
            (p.returncode, out.decode().strip())
            for p, (out, _) in zip(children, outputs, strict=True)
        ]
    finally:
        for p in children:
            if p.returncode is None:
                p.kill()
                await p.wait()


async def tick(worker):
    """One bounded pass: a worker that never finishes its pass fails here, it does not stall."""
    with anyio.fail_after(60):
        return await worker.tick()


async def ended(w, keys):
    return all([len(await revisions(w, k)) == 2 for k in keys])


@pytest.mark.case("hold-expiry-worker")
async def test_worker_ends_each_hold_when_due_and_keeps_serving(case):
    w = case.w
    holds = Holds(w.service, maintenance=w.ctx.principal)
    early = [await place(case, holds, 1) for _ in range(2)]
    late = await place(case, holds, 3)
    kept = await place(case, holds, None)
    worker = HoldExpiry(holds, (w.ctx,), SETTINGS)
    with anyio.fail_after(120):
        async with anyio.create_task_group() as group:
            group.start_soon(worker.serve)
            await anyio.sleep(SETTINGS.interval_seconds * 5)
            assert not any([len(await revisions(w, k)) > 1 for k in (*early, late)])
            w.database.clock.advance(timedelta(seconds=1))
            with anyio.fail_after(30):
                while not await ended(w, early):
                    await anyio.sleep(SETTINGS.interval_seconds)
            assert len(await revisions(w, late)) == 1
            # The worker is still serving: a later expiry is ended without another call.
            w.database.clock.advance(timedelta(seconds=2))
            with anyio.fail_after(30):
                while not await ended(w, [late]):
                    await anyio.sleep(SETTINGS.interval_seconds)
            await worker.close()
    for key in (*early, late):
        history = await revisions(w, key)
        assert history[-1].released_by == w.ctx.principal
        assert history[-1].release_reason == "Preservation expired."
        with pytest.raises(MissingRecord):
            await holds.inspect(w.request(), key)
    assert len(await revisions(w, kept)) == 1
    assert await endings(w) == sorted(k.id for k in (*early, late))
    assert (await holds.inspect(w.request(), kept)).records


@pytest.mark.case("hold-expiry-retry")
async def test_a_failed_pass_is_reported_and_the_next_interval_retries(case, monkeypatch):
    w = case.w
    holds = Holds(w.service, maintenance=w.ctx.principal)
    due = await place(case, holds, 1)
    w.database.clock.advance(timedelta(seconds=1))
    expire, calls = holds.expire, []

    async def flaky(ctx, tenant, limit):
        calls.append(ctx.request_id)
        if len(calls) == 1:
            raise StorageConflict("Another worker committed first.")
        return await expire(ctx, tenant, limit)

    monkeypatch.setattr(holds, "expire", flaky)
    worker = HoldExpiry(holds, (w.ctx,), SETTINGS)
    first = await tick(worker)
    assert first.ended == {w.ctx.tenant: 0}
    assert first.failed == {w.ctx.tenant: StorageConflict.code}
    with anyio.fail_after(120):
        async with anyio.create_task_group() as group:
            group.start_soon(worker.serve)
            with anyio.fail_after(30):
                while not await ended(w, [due]):
                    await anyio.sleep(SETTINGS.interval_seconds)
            await worker.close()
    # Every call had its own request identifier, so no receipt answered for a later page.
    assert len(set(calls)) == len(calls) >= 3


@pytest.mark.case("hold-expiry-close")
async def test_close_lets_the_pass_in_progress_commit(case, monkeypatch):
    w = case.w
    holds = Holds(w.service, maintenance=w.ctx.principal)
    due = await place(case, holds, 1)
    w.database.clock.advance(timedelta(seconds=1))
    expire, entered, release = holds.expire, anyio.Event(), anyio.Event()

    async def slow(ctx, tenant, limit):
        entered.set()
        await release.wait()
        return await expire(ctx, tenant, limit)

    monkeypatch.setattr(holds, "expire", slow)
    worker = HoldExpiry(holds, (w.ctx,), SETTINGS)
    with anyio.fail_after(120):
        async with anyio.create_task_group() as group:
            group.start_soon(worker.serve)
            with anyio.fail_after(30):
                await entered.wait()
            group.start_soon(worker.close)
            await anyio.sleep(SETTINGS.interval_seconds * 3)
            release.set()
    assert await ended(w, [due])
    with pytest.raises(ConfigurationError):
        await worker.serve()


@pytest.mark.case("hold-expiry-close-wakes")
async def test_close_wakes_a_worker_waiting_out_its_interval(case, monkeypatch):
    w = case.w
    holds = Holds(w.service, maintenance=w.ctx.principal)
    expire, waited = holds.expire, anyio.Event()

    async def counted(ctx, tenant, limit):
        result = await expire(ctx, tenant, limit)
        waited.set()
        return result

    monkeypatch.setattr(holds, "expire", counted)
    worker = HoldExpiry(
        holds, (w.ctx,), ExpirySettings.model_validate_json(b'{"interval_seconds": 600, "page": 1}')
    )
    with anyio.fail_after(30):
        async with anyio.create_task_group() as group:
            group.start_soon(worker.serve)
            await waited.wait()
            # The pass has ended and the worker waits out a ten-minute interval: close ends it now.
            await worker.close()


@pytest.mark.case("hold-expiry-close-deadline")
async def test_a_pass_that_outlasts_the_close_deadline_is_cut_off_and_reported(case, monkeypatch):
    w = case.w
    holds = Holds(w.service, maintenance=w.ctx.principal)
    due = await place(case, holds, 1)
    w.database.clock.advance(timedelta(seconds=1))
    entered = anyio.Event()

    async def stuck(ctx, tenant, limit):
        entered.set()
        await anyio.sleep_forever()

    monkeypatch.setattr(holds, "expire", stuck)
    settings = ExpirySettings.model_validate_json(
        b'{"interval_seconds": 0.02, "page": 1, "close_seconds": 0.2}'
    )
    worker = HoldExpiry(holds, (w.ctx,), settings)
    with anyio.fail_after(30):
        async with anyio.create_task_group() as group:
            group.start_soon(worker.serve)
            await entered.wait()
            with pytest.raises(OperationTimeout):
                await worker.close()
    # Nothing of the cut-off pass committed: the hold is still in force.
    assert not await ended(w, [due])


@pytest.mark.case("hold-expiry-configuration")
async def test_worker_runs_only_as_the_maintenance_principal(case):
    w = case.w
    holds = Holds(w.service, maintenance=w.ctx.principal)
    for contexts in ((), (case.actors[0],), (w.ctx, w.request())):
        with pytest.raises(ConfigurationError):
            HoldExpiry(holds, contexts, SETTINGS)
    for wrong in ({"interval_seconds": 0, "page": 1}, {"interval_seconds": 1, "page": 0}):
        with pytest.raises(ValidationError):
            ExpirySettings.model_validate(wrong)


@pytest.mark.case("hold-expiry-processes")
async def test_two_worker_processes_on_one_store_end_each_hold_once(case):
    w = case.w
    holds = Holds(w.service, maintenance=w.ctx.principal)
    due = [await place(case, holds, 1) for _ in range(4)]
    w.database.clock.advance(timedelta(seconds=1))
    results = await processes(w, 2)
    assert [code for code, _ in results] == [0, 0]
    counts = [json.loads(out)["ended"][w.ctx.tenant] for _, out in results]
    # A pass that met the other process's commit stops for this interval; the next pass resumes.
    rest = (await tick(HoldExpiry(restarted(w), (w.ctx,), SETTINGS))).ended[w.ctx.tenant]
    assert sum(counts) + rest == 4 and max(counts) > 0
    assert await ended(w, due)
    assert await ended(w, due)
    assert await endings(w) == sorted(k.id for k in due)


@pytest.mark.case("hold-expiry-kill")
async def test_worker_killed_inside_a_page_is_resumed_by_a_fresh_worker(case):
    w = case.w
    holds = Holds(w.service, maintenance=w.ctx.principal)
    due = [await place(case, holds, 1) for _ in range(3)]
    w.database.clock.advance(timedelta(seconds=1))
    page = ExpirySettings(interval_seconds=0.02, page=2)
    [(code, out)] = await processes(w, 1, "inside-page", page)
    assert code < 0 and out == "killed"
    # Raw: nothing of the interrupted page was committed; all three holds are still due.
    assert [len(await revisions(w, k)) for k in due] == [1, 1, 1]
    assert await endings(w) == []
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert set(await (await knowledge_data(unit)).expiring(w.database.clock.now(), 10)) == set(
            due
        )
    # Delivered: an expired hold already refuses inspection, before any worker has run.
    with pytest.raises(MissingRecord):
        await holds.inspect(w.request(), due[0])
    result = await tick(HoldExpiry(restarted(w), (w.ctx,), page))
    assert result.ended == {w.ctx.tenant: 3} and result.failed == {}
    assert await ended(w, due)
    assert await endings(w) == sorted(k.id for k in due)
    assert (await tick(HoldExpiry(restarted(w), (w.ctx,), page))).ended == {w.ctx.tenant: 0}
