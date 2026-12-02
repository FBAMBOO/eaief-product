import asyncio
import json
from datetime import timedelta

import anyio
import pytest

from eaief.adapters.sources.local import MemoryConnector
from eaief.kernel.errors import DeliveryFailed, StorageConflict
from eaief.model import JsonObject
from eaief.ports.source_runtime import FeedPosition
from eaief.services.sources import Ingestion, Sources
from eaief.services.sources.objects import ObjectWriter
from tests.integration.test_source_manifest import activate, stored
from tests.policy.examples import permit
from tests.sources.intake import rows

pytestmark = [
    pytest.mark.resilience,
    pytest.mark.anyio,
    pytest.mark.ac("WP05-A2"),
    pytest.mark.case("durable-ingestion"),
]
FILES = {f"note-{i}.txt": f"Observation {i}." for i in range(6)}


async def setup(world):
    await world.install(permit("*"))
    sources = Sources(world.service, {})
    target = await activate(world, sources, "memory", {"records": FILES})
    return Ingestion(sources, batch_size=2), target


async def cursor(world):
    return json.loads((await stored(world, "ingestion_cursors"))[0]["document"])


@pytest.mark.parametrize(
    ("boundary", "committed"), [("before", 0), ("inside", 0), ("cursor", 0), ("between", 2)]
)
async def test_interruption_rolls_back_exact_batch_and_resumes(
    world, monkeypatch, boundary, committed
):
    ingest, target = await setup(world)
    calls = 0
    change_feed, observe, save = (
        MemoryConnector.change_feed,
        ObjectWriter.observe,
        Ingestion._save_cursor,
    )

    async def fetch(self, ctx, position, limit):
        nonlocal calls
        calls += 1
        if (boundary == "before" and calls == 1) or (boundary == "between" and calls == 2):
            raise asyncio.CancelledError
        return await change_feed(self, ctx, position, limit)

    async def write(self, unit, result, size):
        await observe(self, unit, result, size)
        if boundary == "inside":
            raise asyncio.CancelledError

    async def write_cursor(data, ref, current):
        await save(data, ref, current)
        if boundary == "cursor" and current.position:
            raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(MemoryConnector, "change_feed", fetch)
        patch.setattr(ObjectWriter, "observe", write)
        patch.setattr(Ingestion, "_save_cursor", staticmethod(write_cursor))
        with pytest.raises(asyncio.CancelledError):
            await ingest.run(world.request(), target)
    at_stop = await cursor(world)
    assert at_stop["phase"] == "changes"
    assert (FeedPosition.decode(at_stop["position"]).last if at_stop["position"] else "") == (
        "note-1.txt" if committed else ""
    )
    before, _, events = await rows(world)
    assert set(before) == set(sorted(FILES)[:committed]) and len(events) == committed
    # Resume using a fresh service instance with the same durable store.
    result = await Ingestion(Sources(world.service, {}), batch_size=2).run(world.request(), target)
    histories, tombstones, events = await rows(world)
    assert set(histories) == set(FILES) and len(events) == len(FILES) and not tombstones
    assert all(
        len(h) == 1 and h[0].provenance.snapshot == result.snapshot for h in histories.values()
    )
    assert (await cursor(world))["phase"] == "done"


@pytest.mark.parametrize("boundary", ["inside", "between", "cursor"])
async def test_deletions_only_resume_across_multiple_pages(world, monkeypatch, boundary):
    ingest, target = await setup(world)
    await ingest.run(world.request(), target)
    survivor = "note-5.txt"
    target = await ingest.sources.configure(
        world.request(), target, JsonObject({"records": {survivor: FILES[survivor]}}), {}
    )
    feed, delete, save = MemoryConnector.tombstones, ObjectWriter.delete, Ingestion._save_cursor

    async def fetch(self, ctx, position, limit):
        if boundary == "between" and FeedPosition.decode(position.position).last:
            raise asyncio.CancelledError
        return await feed(self, ctx, position, limit)

    async def write(self, unit, tombstone):
        await delete(self, unit, tombstone)
        if boundary == "inside" and tombstone.locator == "note-2.txt":
            raise asyncio.CancelledError

    async def write_cursor(data, ref, current):
        await save(data, ref, current)
        if (
            boundary == "cursor"
            and current.position
            and FeedPosition.decode(current.position).last == "note-3.txt"
        ):
            raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(MemoryConnector, "tombstones", fetch)
        patch.setattr(ObjectWriter, "delete", write)
        patch.setattr(Ingestion, "_save_cursor", staticmethod(write_cursor))
        with pytest.raises(asyncio.CancelledError):
            await ingest.run(world.request(), target)
    stopped = await cursor(world)
    assert stopped["phase"] == "deletions"
    assert FeedPosition.decode(stopped["position"]).last == "note-1.txt"
    _, deletions, events = await rows(world)
    assert sorted(t.locator for t in deletions) == sorted(FILES)[:2] and len(events) == 8
    await Ingestion(Sources(world.service, {}), batch_size=2).run(world.request(), target)
    histories, deletions, events = await rows(world)
    assert sorted(t.locator for t in deletions) == sorted(FILES)[:-1]
    assert len(events) == 11 and (await cursor(world))["phase"] == "done"
    for key, history in histories.items():
        assert [r.lifecycle_status.value for r in history] == (
            ["raw"] if key == survivor else ["raw", "revoked"]
        )


@pytest.mark.parametrize("expire", [False, True])
async def test_source_lease_refuses_contender_and_fences_expired_writer(world, monkeypatch, expire):
    ingest, target = await setup(world)
    captured, proceed = anyio.Event(), anyio.Event()
    original = ingest._inspect

    async def held(run, current, record):
        result = await original(run, current, record)
        captured.set()
        await proceed.wait()
        return result

    monkeypatch.setattr(ingest, "_inspect", held)
    started = asyncio.create_task(ingest.run(world.request(), target))
    try:
        with anyio.fail_after(15):
            await captured.wait()
            second = Ingestion(ingest.sources, batch_size=2)
            if expire:
                world.database.clock.advance(timedelta(seconds=301))
                await second.run(world.request(), target)
            else:
                with pytest.raises(StorageConflict, match="leased"):
                    await second.run(world.request(), target)
    finally:
        proceed.set()
    if expire:
        with pytest.raises(StorageConflict, match=r"lease|fence"):
            await started
    else:
        await started
    histories, _, events = await rows(world)
    assert set(histories) == set(FILES) and len(events) == len(FILES)


async def test_midway_transport_failure_is_bounded_and_recovers_from_durable_position(
    world, monkeypatch
):
    ingest, target = await setup(world)
    original = MemoryConnector.change_feed
    attempts = []

    async def interrupted(self, ctx, position, limit):
        if FeedPosition.decode(position.position).last:
            attempts.append(position.position)
            raise DeliveryFailed("Synthetic upstream failure.")
        return await original(self, ctx, position, limit)

    with monkeypatch.context() as patch:
        patch.setattr(MemoryConnector, "change_feed", interrupted)
        with pytest.raises(DeliveryFailed, match="transport unavailable"):
            await ingest.run(world.request(), target)
    assert len(attempts) == 3 and len(set(attempts)) == 1
    degraded = await ingest.sources.current(world.request(), target)
    assert (await ingest.sources.read(world.request(), degraded)).source.state == "degraded"
    assert len((await rows(world))[0]) == 2
    recovered = await ingest.run(world.request(), degraded)
    assert (await ingest.sources.read(world.request(), recovered.source)).source.state == "active"
    histories, _, events = await rows(world)
    assert set(histories) == set(FILES) and len(events) == len(FILES)


async def test_worker_health_transitions_have_separate_administrative_permits(world, monkeypatch):
    from dataclasses import replace

    ingest, target = await setup(world)
    operator = await world.identity.create_principal(
        world.request(), world.target("other_registered", "pri"), "Source operator"
    )
    caller = replace(world.request(), principal=operator.id)
    ingest = Ingestion(ingest.sources, lifecycle_context=world.request(), transport_attempts=1)

    async def unavailable(self, ctx, cursor, limit):
        raise DeliveryFailed("Synthetic outage.")

    with monkeypatch.context() as patch:
        patch.setattr(MemoryConnector, "change_feed", unavailable)
        with pytest.raises(DeliveryFailed):
            await ingest.run(caller, target)
    degraded = await ingest.sources.current(world.request(), target)
    result = await ingest.run(world.request(caller), degraded)
    assert (await ingest.sources.read(world.request(), result.source)).source.state == "active"
    from tests.security.test_source_boundaries import audits

    records = await audits(world)
    for action in ("admin.source.degraded", "admin.source.active"):
        assert any(
            a.action == action and a.actor == world.ctx.principal and a.outcome == "permit"
            for a in records
        )
    assert any(
        a.action == "source.ingest" and a.actor == operator.id and a.outcome == "permit"
        for a in records
    )
