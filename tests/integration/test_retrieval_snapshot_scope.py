"""Retrieval context ownership and committed scope rows, observed outside the tested unit."""

import asyncio
from contextlib import AsyncExitStack

import anyio
import pytest
from sqlalchemy import event, text
from sqlalchemy.util import await_only

from eaief.kernel.errors import StorageError
from eaief.model import OriginalPrompt
from eaief.ports import transaction
from eaief.ports.index_storage import retrieval_snapshot
from tests.storage.examples import Examples, context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("Issue35"),
    pytest.mark.case("snapshot-scope"),
]


async def committed_scopes(database, ctx):
    async with database.admin.begin() as observer:
        if database.name == "postgres":
            await observer.exec_driver_sql("SET TRANSACTION READ ONLY")
            await observer.execute(
                text("SELECT set_config('app.tenant', :tenant, true)"), {"tenant": ctx.tenant}
            )
        return await observer.scalar(
            text("SELECT count(*) FROM transaction_scope WHERE tenant = :tenant"),
            {"tenant": ctx.tenant},
        )


@pytest.mark.parametrize(
    "ending", ["normal", "body_error", "cancel", "rollback", "commit", "ordinary_reader"]
)
async def test_retrieval_context_owns_termination(database, ending):
    ctx = context()
    assert await committed_scopes(database, ctx) == 0

    async def read():
        manager = (
            transaction(database.store, ctx, write=False)
            if ending == "ordinary_reader"
            else retrieval_snapshot(database.store, ctx)
        )
        async with manager as unit:
            repo = await unit.repository(OriginalPrompt)
            assert await repo.count() == 0
            if ending in {"commit", "rollback"}:
                finalizations = []

                def finished(connection):
                    finalizations.append(connection)

                engine = database.store.engine.sync_engine
                event.listen(engine, "commit", finished)
                event.listen(engine, "rollback", finished)
                try:
                    with pytest.raises(StorageError, match="snapshot context owns"):
                        await (unit.commit() if ending == "commit" else unit.rollback())
                finally:
                    event.remove(engine, "commit", finished)
                    event.remove(engine, "rollback", finished)
                assert finalizations == []
                assert await committed_scopes(database, ctx) == 0
                assert await repo.count() == 0
            elif ending == "body_error":
                raise ValueError("Interrupted test read")
            elif ending == "cancel":
                asyncio.get_running_loop().call_soon(asyncio.current_task().cancel)
                await anyio.sleep_forever()

    if ending == "body_error":
        with pytest.raises(ValueError, match="Interrupted test read"):
            await read()
    elif ending == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await asyncio.create_task(read())
    else:
        await read()
    expected = int(database.name == "postgres" and ending == "ordinary_reader")
    assert await committed_scopes(database, ctx) == expected


async def test_store_without_native_snapshot_lends_its_read_ports(database):
    class OrdinaryStore:
        begin = database.store.begin

    ctx = context()
    async with retrieval_snapshot(OrdinaryStore(), ctx) as unit:
        with pytest.raises(StorageError):
            await unit.commit()
        assert await (await unit.repository(OriginalPrompt)).count() == 0
    assert await committed_scopes(database, ctx) == 0


@pytest.mark.postgres
async def test_cleanup_between_snapshot_read_and_bind_preserves_ranking_view(pg_database):
    db, ctx = pg_database, context()
    examples = Examples(db.clock, ctx)
    async with transaction(db.store, ctx) as writer:
        await (await writer.repository(OriginalPrompt)).append(examples.prompt(), 0)

    first_read, peer_committed = anyio.Event(), anyio.Event()

    def after_read(conn, cursor, sql, params, execution, many):
        if not first_read.is_set() and "FROM pg_roles" in sql:
            first_read.set()
            await_only(peer_committed.wait())

    async def peer():
        await first_read.wait()
        async with transaction(db.store, ctx) as writer:
            await (await writer.repository(OriginalPrompt)).append(examples.prompt(), 0)
        peer_committed.set()

    event.listen(db.store.engine.sync_engine, "after_cursor_execute", after_read)
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(peer)
            async with retrieval_snapshot(db.store, ctx) as unit:
                assert await (await unit.repository(OriginalPrompt)).count() == 1
    finally:
        event.remove(db.store.engine.sync_engine, "after_cursor_execute", after_read)
    async with retrieval_snapshot(db.store, ctx) as unit:
        assert await (await unit.repository(OriginalPrompt)).count() == 2


@pytest.mark.postgres
async def test_scope_rows_bounded_under_snapshot_and_mixed_load(pg_database):
    db, ctx = pg_database, context()
    examples = Examples(db.clock, ctx)
    width = 4
    for _ in range(5):
        async with AsyncExitStack() as open_snapshots:
            for _ in range(width):
                await open_snapshots.enter_async_context(retrieval_snapshot(db.store, ctx))
            assert await committed_scopes(db, ctx) == 0
        assert await committed_scopes(db, ctx) == 0

    for completed in range(5):
        async with AsyncExitStack() as open_snapshots:
            snapshots = [
                await open_snapshots.enter_async_context(retrieval_snapshot(db.store, ctx))
                for _ in range(2)
            ]
            async with AsyncExitStack() as readers:
                for _ in range(width - len(snapshots)):
                    await readers.enter_async_context(transaction(db.store, ctx, write=False))
            # Both ordinary readers committed while the two ranking views were open.
            committed = await committed_scopes(db, ctx)
            assert 1 <= committed <= width - len(snapshots)
            async with transaction(db.store, ctx) as writer:
                await (await writer.repository(OriginalPrompt)).append(examples.prompt(), 0)
                assert await committed_scopes(db, ctx) == committed
            assert await committed_scopes(db, ctx) == 1
            for snapshot in snapshots:
                assert await (await snapshot.repository(OriginalPrompt)).count() == completed
        assert await committed_scopes(db, ctx) == 1
    async with retrieval_snapshot(db.store, ctx) as unit:
        assert await (await unit.repository(OriginalPrompt)).count() == 5
