import pytest
from sqlalchemy.engine import URL

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate
from eaief.kernel.errors import InvalidValue, StorageBusy, StorageConflict
from eaief.model import OriginalPrompt
from eaief.ports import transaction
from tests.storage.examples import Examples, changed, context, reference, together

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.resilience,
    pytest.mark.ac("WP03-A3"),
    pytest.mark.case("concurrent-commands"),
]


async def test_fifty_identical_commands_produce_one_effect(database):
    ctx = context()
    examples = Examples(database.clock, ctx)
    command = examples.command()
    replies, effects = [], []

    async def call(_):
        async with transaction(database.store, ctx) as unit:
            bound = await unit.idempotency("intake")

            async def effect():
                record = examples.prompt()
                await (await unit.repository(OriginalPrompt)).append(record, 0)
                effects.append(record)
                return reference(record)

            replies.append(await bound.execute(command, effect))

    await together(50, call)
    assert len(effects) == 1 and replies == [reference(effects[0])] * 50
    async with transaction(database.store, ctx, write=False) as unit:
        assert await (await unit.repository(OriginalPrompt)).list() == tuple(effects)
        binding = await (await unit.idempotency("intake")).lookup(command.idempotency_key)
        assert binding.result == replies[0]


async def test_replay_conflict_full_envelope_operation_and_tenant(database):
    ctx = context()
    ex = Examples(database.clock, ctx)
    command = ex.command()
    first = reference(ex.prompt())
    effects = []

    async def effect():
        effects.append(first)
        return first

    async def execute(ctx, cmd, operation="intake", action=effect):
        async with transaction(database.store, ctx) as unit:
            return await (await unit.idempotency(operation)).execute(cmd, action)

    assert await execute(ctx, command) == await execute(ctx, command) == first
    assert len(effects) == 1
    other_id = changed(command, id=ex.ids.new("cmd"))
    assert other_id.digest == command.digest
    for request, candidate in [
        (ctx, other_id),
        (ctx, changed(command, created_by="second")),
        (context(principal="second"), command),
    ]:
        with pytest.raises(StorageConflict):
            await execute(request, candidate)
    assert await execute(ctx, command, "separate operation") == first and len(effects) == 2
    foreign = context("studio")
    foreign_ref = reference(Examples(database.clock, foreign).prompt())

    async def foreign_effect():
        return foreign_ref

    assert (
        await execute(foreign, changed(command, tenant=foreign.tenant), action=foreign_effect)
        == foreign_ref
    )
    with pytest.raises(InvalidValue):
        await execute(foreign, command)
    with pytest.raises(InvalidValue):
        await execute(foreign, changed(command, tenant=foreign.tenant), "wrong response")


async def test_two_concurrent_successors_have_one_winner(database):
    ctx = context()
    seed = Examples(database.clock, ctx).prompt()
    async with transaction(database.store, ctx) as unit:
        await (await unit.repository(OriginalPrompt)).append(seed, 0)
    winners, losers = [], []

    async def attempt(i):
        item = changed(seed, revision=2, text=f"Candidate {i}")
        try:
            async with transaction(database.store, ctx) as unit:
                await (await unit.repository(OriginalPrompt)).append(item, 1)
        except StorageConflict:
            losers.append(i)
        else:
            winners.append(item)

    await together(2, attempt)
    assert len(winners) == len(losers) == 1
    async with transaction(database.store, ctx) as unit:
        assert await (await unit.repository(OriginalPrompt)).history(seed.id) == (seed, *winners)


async def test_sqlite_writer_timeout_and_positive_recovery(tmp_path, anyio_backend):
    from eaief.kernel.clock import SystemClock

    engine = database_engine(
        URL.create("sqlite", database=str(tmp_path / "busy.sqlite")), timeout_ms=25
    )
    store = SQLStore(engine, SystemClock(), timeout_ms=25)
    try:
        await migrate(engine, "upgrade")
        async with transaction(store, context()) as first:
            assert (await first.scope.db.exec_driver_sql("PRAGMA foreign_keys")).scalar_one() == 1
            with pytest.raises(StorageBusy) as refused:
                await store.begin(context())
            assert refused.value.code == "storage-busy"
        async with transaction(store, context()) as unit:
            assert await (await unit.repository(OriginalPrompt)).count() == 0
    finally:
        await engine.dispose()


async def test_direct_bindings_reject_different_responses_and_corrupt_storage(database):
    from sqlalchemy import update

    from eaief.adapters.storage.schema import bindings
    from eaief.kernel.canonical import canonical_json, digest
    from eaief.kernel.errors import StorageIntegrity
    from eaief.model import IdempotencyEntry
    from tests.storage.examples import bind_admin

    ctx = context()
    ex = Examples(database.clock, ctx)
    first, other = (
        IdempotencyEntry(key="read", fingerprint=digest("content"), result=reference(ex.prompt()))
        for _ in range(2)
    )
    async with transaction(database.store, ctx) as unit:
        with pytest.raises(InvalidValue):
            await unit.idempotency(" ")
        requests = await unit.idempotency("read")
        await requests.bind(first)
        await requests.bind(first)
        assert await requests.lookup("read") == first
    with pytest.raises(StorageConflict):
        async with transaction(database.store, ctx) as unit:
            await (await unit.idempotency("read")).bind(other)
    async with database.admin.begin() as con:
        await bind_admin(con, ctx)
        await con.execute(
            update(bindings)
            .where(bindings.c.tenant == ctx.tenant)
            .values(wire=canonical_json(other.model_dump(mode="json")))
        )
    async with transaction(database.store, ctx, write=False) as unit:
        with pytest.raises(StorageIntegrity):
            await (await unit.idempotency("read")).lookup(first.key)
