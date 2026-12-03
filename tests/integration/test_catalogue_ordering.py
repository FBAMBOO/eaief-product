"""A writer cannot retroactively change a knowledge instant served by another process."""

import io
import json
import sys
from contextlib import asynccontextmanager
from datetime import timedelta

import anyio
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream
from sqlalchemy import text

from eaief.adapters.storage.catalogue import SQLCatalogueData
from tests.catalog.examples import Workshop, finding
from tests.catalog.reader import reply

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_reader_frames_have_one_utf8_line_terminator(newline, monkeypatch):
    raw = io.BytesIO()
    with io.TextIOWrapper(raw, encoding="ascii", newline=newline) as output:
        with monkeypatch.context() as patch:
            patch.setattr(sys, "stdout", output)
            reply("ready")
            reply("locking")
            reply('{"value":"café"}')
        assert raw.getvalue() == b'ready\nlocking\n{"value":"caf\xc3\xa9"}\n'


@asynccontextmanager
async def reader(world, instant):
    settings = dict(
        dsn=world.database.store.engine.url.render_as_string(hide_password=False),
        tenant=world.ctx.tenant,
        principal=world.ctx.principal,
        at=instant.isoformat(),
    )
    if world.database.name == "postgres":
        async with world.database.admin.connect() as connection:
            settings["schema"] = await connection.scalar(text("SELECT current_schema()"))
    async with await anyio.open_process([sys.executable, "-m", "tests.catalog.reader"]) as process:
        with anyio.fail_after(35):
            stream = BufferedByteReceiveStream(process.stdout)

            async def send(message):
                await process.stdin.send(json.dumps(message).encode("utf-8") + b"\n")

            async def line():
                return (await stream.receive_until(b"\n", 16384)).decode("utf-8")

            await send(settings)
            assert await line() == "ready"
            try:
                yield send, line
            finally:
                await process.stdin.aclose()
            assert await process.wait() == 0


async def test_frozen_clock_and_independent_skew_preserve_served_instants(world):
    w = await Workshop(world).install()
    at = world.database.clock.now()
    records = {"first": finding(value=1)}
    ref = await w.source(records, ["kiln"], "inspection")
    await w.ingest(ref)
    assert await w.derive(ref) == 1
    async with reader(world, at) as (send, line):

        async def read(known):
            await send({"instant": known.isoformat(), "observe_lock": False})
            return json.loads(await line())

        first = await read(at)
        assert (first["kind"], first["value"]) == ("fact", 1)
        later = at + timedelta(minutes=3)
        assert await read(later) == first
        ref = await w.sources.configure(
            world.request(), ref, w.configuration(records | {"another": finding(value=2)}), {}
        )
        await w.ingest(ref)
        assert await w.derive(ref) == 1
        assert await read(at) == first
        assert await read(later) == first
        after = await read(later + timedelta(microseconds=1))
        assert after["kind"] == "conflict" and len(after["witnesses"]) == 2


async def test_writer_in_flight_and_reader_use_independent_connections(world, monkeypatch):
    w = await Workshop(world).install()
    at = world.database.clock.now()
    records = {"old": finding(value=1)}
    ref = await w.source(records, ["kiln"], "inspection")
    await w.ingest(ref)
    assert await w.derive(ref) == 1
    records["another"] = finding(value=2)
    ref = await w.sources.configure(world.request(), ref, w.configuration(records), {})
    await w.ingest(ref)
    assigned, commit = anyio.Event(), anyio.Event()
    original = SQLCatalogueData.add_evidence

    async def hold(data, key, evidence):
        await original(data, key, evidence)
        assigned.set()
        await commit.wait()

    monkeypatch.setattr(SQLCatalogueData, "add_evidence", hold)
    async with reader(world, at) as (send, line):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(w.derive, ref)
            await assigned.wait()
            await send({"instant": at.isoformat(), "observe_lock": True})
            assert await line() == "locking"
            commit.set()
            first = json.loads(await line())
        await send({"instant": at.isoformat(), "observe_lock": False})
        assert json.loads(await line()) == first
        assert (first["kind"], first["value"]) == ("fact", 1)
        await send({"instant": (at + timedelta(microseconds=1)).isoformat(), "observe_lock": False})
        assert json.loads(await line())["kind"] == "conflict"


async def exercise_snapshot_contention(world, monkeypatch, *, fail_before_permit):
    from eaief.kernel.errors import OperationTimeout, StorageConflict
    from eaief.ports import transaction

    w = await Workshop(world).install()
    now = world.database.clock.now()
    ref = await w.source({"one": finding(value=1)}, ["kiln"], "inspection")
    await w.ingest(ref)
    await w.derive(ref)
    locked, release = anyio.Event(), anyio.Event()
    original = world.service.enforce

    async def competing_writer(*, task_status):
        async with transaction(world.database.store, world.ctx):
            locked.set()
            task_status.started()
            await release.wait()

    with anyio.fail_after(10):
        async with anyio.create_task_group() as group:

            async def audited(*args, **kwargs):
                if fail_before_permit:
                    raise OperationTimeout("The test permit expired before it was issued.")
                result = await original(*args, **kwargs)
                await group.start(competing_writer)
                return result

            with monkeypatch.context() as patch:
                patch.setattr(world.service, "enforce", audited)
                patch.setattr(world.service, "timeout", 1.5)
                try:
                    with pytest.raises((OperationTimeout, StorageConflict)):
                        await w.resolve("kiln", "inspection", now, now)
                finally:
                    release.set()
    if fail_before_permit:
        assert not locked.is_set()
    else:
        assert locked.is_set(), "The competing writer did not acquire the post-permit lock."
    assert (await w.resolve("kiln", "inspection", now, now)).value == 1


async def test_reader_contending_after_its_permit_fails_within_the_lock_deadline(
    world, monkeypatch
):
    await exercise_snapshot_contention(world, monkeypatch, fail_before_permit=False)


async def test_early_permit_refusal_leaves_no_writer_waiting(world, monkeypatch):
    await exercise_snapshot_contention(world, monkeypatch, fail_before_permit=True)


async def test_sqlite_catalogue_reservation_restores_the_borrowed_connection(tmp_path):
    from sqlalchemy import URL

    from eaief.adapters.storage.catalogue import reserve_sqlite_snapshot
    from eaief.adapters.storage.connection import database_engine
    from eaief.adapters.storage.operations import migrate
    from eaief.kernel.errors import ConfigurationError, StorageConflict

    url = URL.create("sqlite", database=str(tmp_path / "snapshot.sqlite"))
    engine = database_engine(url, timeout_ms=1234)
    try:
        await migrate(engine, "upgrade")
        async with engine.connect() as writer, engine.connect() as reader:

            async def timeout():
                return (await reader.exec_driver_sql("PRAGMA busy_timeout")).scalar_one()

            await writer.exec_driver_sql("BEGIN IMMEDIATE")
            with pytest.raises(StorageConflict):
                await reserve_sqlite_snapshot(reader, 1234)
            assert await timeout() == 1234
            await writer.rollback()
            await reserve_sqlite_snapshot(reader, 1234)
            assert await timeout() == 1234
            await reader.rollback()
            with pytest.raises(ConfigurationError):
                await reserve_sqlite_snapshot(reader, 4321)
            assert await timeout() == 1234
    finally:
        await engine.dispose()
