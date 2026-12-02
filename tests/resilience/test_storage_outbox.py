from datetime import timedelta

import pytest

from eaief.adapters.storage.outbox import dispatch_one
from eaief.kernel.errors import InvalidValue, StorageConflict
from eaief.model import OriginalPrompt
from eaief.ports import transaction
from tests.storage.examples import Examples, context, together

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.resilience,
    pytest.mark.ac("WP03-A4"),
    pytest.mark.case("outbox-crash-and-order"),
]


class Sink:
    def __init__(self, crash=False):
        self.events = []
        self.crash = crash

    async def publish(self, ctx, event):
        assert event.tenant == ctx.tenant
        self.events.append(event.id)
        if self.crash:
            self.crash = False
            raise RuntimeError("Simulated crash after publication")


async def test_change_and_events_roll_back_or_commit_together(database):
    ctx = context()
    ex = Examples(database.clock, ctx)
    record, event = ex.prompt(), ex.event()
    with pytest.raises(RuntimeError):
        async with transaction(database.store, ctx) as unit:
            await (await unit.repository(OriginalPrompt)).append(record, 0)
            await (await unit.outbox()).append(event)
            raise RuntimeError("Simulated crash before commit")
    sink = Sink()
    assert not await dispatch_one(database.store, ctx, sink, "worker", 10)
    async with transaction(database.store, ctx) as unit:
        repo = await unit.repository(OriginalPrompt)
        assert await repo.count() == 0
        await repo.append(record, 0)
        await (await unit.outbox()).append(event)
    # The producer is gone; a new dispatcher starts from committed state alone.
    from eaief.adapters.storage import SQLStore

    await database.store.engine.dispose()
    restarted = SQLStore(database.store.engine, database.clock)
    assert await dispatch_one(restarted, ctx, sink, "restarted", 10)
    assert sink.events == [event.id]
    async with transaction(database.store, ctx, write=False) as unit:
        assert await (await unit.repository(OriginalPrompt)).list() == (record,)


async def test_crash_after_publish_replays_before_next_event(database):
    ctx = context()
    ex = Examples(database.clock, ctx)
    events = [ex.event() for _ in range(3)]
    for event in events:
        async with transaction(database.store, ctx) as unit:
            await (await unit.outbox()).append(event)
    sink = Sink(crash=True)
    with pytest.raises(RuntimeError, match="after publication"):
        await dispatch_one(database.store, ctx, sink, "interrupted", 5)
    assert not await dispatch_one(database.store, ctx, sink, "other", 5)
    database.clock.advance(timedelta(seconds=6))
    for event in events:
        assert await dispatch_one(database.store, ctx, sink, "restarted", 5)
        assert sink.events[-1] == event.id
    assert sink.events == [events[0].id] + [e.id for e in events]
    assert not await dispatch_one(database.store, ctx, sink, "restarted", 5)


async def test_concurrent_dispatchers_preserve_each_stream_and_refuse_stale_fences(database):
    ctx = context()
    streams = [
        [ex.event() for _ in range(3)]
        for ex in [Examples(database.clock, ctx), Examples(database.clock, ctx)]
    ]
    for batch in zip(*streams, strict=True):
        async with transaction(database.store, ctx) as unit:
            for event in batch:
                await (await unit.outbox()).append(event)
    async with transaction(database.store, ctx) as unit:
        old = await (await unit.outbox()).claim("disconnected", 2)
    database.clock.advance(timedelta(seconds=3))
    with pytest.raises(StorageConflict):
        async with transaction(database.store, ctx) as unit:
            await (await unit.outbox()).acknowledge(old)
    sink = Sink()

    async def drain(i):
        while await dispatch_one(database.store, ctx, sink, f"worker-{i}", 5):
            pass

    await together(4, drain)
    assert len(sink.events) == 6
    for stream in streams:
        ids = [e.id for e in stream]
        assert [e for e in sink.events if e in ids] == ids


async def test_invalid_event_poison_rolls_back_prior_state(database):
    ctx = context()
    ex = Examples(database.clock, ctx)
    unit = await database.store.begin(ctx)
    record = ex.prompt()
    await (await unit.repository(OriginalPrompt)).append(record, 0)
    with pytest.raises(InvalidValue):
        await (await unit.outbox()).append(Examples(database.clock, context("studio")).event())
    with pytest.raises(StorageConflict):
        await unit.commit()
    async with transaction(database.store, ctx, write=False) as unit:
        assert await (await unit.repository(OriginalPrompt)).count() == 0


async def test_outbox_checks_claim_identity_and_complete_wire_before_delivery(database):
    import json
    from dataclasses import replace

    from sqlalchemy import update

    from eaief.adapters.storage.records import wire
    from eaief.adapters.storage.schema import outbox
    from eaief.kernel.canonical import canonical_json
    from eaief.kernel.errors import StorageIntegrity
    from tests.storage.examples import bind_admin

    ctx = context()
    ex = Examples(database.clock, ctx)
    event = ex.event()
    async with transaction(database.store, ctx) as unit:
        queue = await unit.outbox()
        await queue.append(event)
        claim = await queue.claim("worker", 5)
        assert await queue.read(claim) == event
        with pytest.raises(StorageConflict):
            await queue.read(replace(claim, sequence=claim.sequence + 1))
    async with database.admin.begin() as con:
        await bind_admin(con, ctx)
        raw = canonical_json(json.loads(wire(event)) | {"createdby": "changed"})
        await con.execute(update(outbox).where(outbox.c.tenant == ctx.tenant).values(wire=raw))
    async with transaction(database.store, ctx, write=False) as unit:
        with pytest.raises(StorageIntegrity):
            await (await unit.outbox()).read(claim)


async def test_delivery_requires_the_stream_lease_and_current_head(database):
    from dataclasses import replace

    from eaief.kernel.refs import Ref
    from eaief.ports.storage import OutboxClaim

    ctx = context()
    ex = Examples(database.clock, ctx)
    event = ex.event()
    async with transaction(database.store, ctx) as unit:
        queue = await unit.outbox()
        await queue.append(event)
        application_lease = await (await unit.leases()).acquire(
            Ref("other_registered", event.subject, 1, ctx.tenant), "application", 60
        )
        with pytest.raises(StorageConflict):
            await queue.read(OutboxClaim(event.id, 1, application_lease))
        actual = await queue.claim("delivery", 60)
        alternate_revision = replace(actual.lease.resource, revision=2)
        different = actual.lease.model_dump(mode="python", exclude={"resource"})
        from eaief.model import Lease

        with pytest.raises(StorageConflict):
            await queue.read(replace(actual, lease=Lease(resource=alternate_revision, **different)))
        assert await queue.read(actual) == event
        await queue.acknowledge(actual)
