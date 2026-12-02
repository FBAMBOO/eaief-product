import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import DBAPIError

from eaief.adapters.storage.schema import policy_bundles, security_state
from eaief.kernel.errors import MissingRecord, StorageIntegrity
from eaief.model import JsonObject
from eaief.model.policy import epoch
from eaief.ports import transaction
from tests.storage.examples import context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.security,
    pytest.mark.ac("WP04-A4"),
    pytest.mark.case("policy-storage-isolation"),
]


async def test_security_state_and_bundle_reads_are_tenant_scoped(database):
    a, b = context(), context("studio")
    value = JsonObject({"notice": "Synthetic content."})
    async with transaction(database.store, a) as unit:
        state = await unit.security()
        address = await state.save_bundle(value)
        assert await state.save_bundle(value) == address
        await state.put("test", "same", value)
    async with transaction(database.store, b) as unit:
        state = await unit.security()
        assert await state.get("test", "same") is None
        with pytest.raises(MissingRecord):
            await state.bundle(address)
        await state.put("test", "same", JsonObject({"notice": "Other tenant"}))
    async with transaction(database.store, a, False) as unit:
        state = await unit.security()
        assert await state.get("test", "same") == await state.bundle(address) == value


@pytest.mark.postgres
@pytest.mark.parametrize("table", [policy_bundles, security_state], ids=["bundles", "identity"])
async def test_raw_postgres_rls_rejects_foreign_rows_with_own_control(pg_database, table):
    a, b = context(), context("studio")
    value = JsonObject({"text": "Synthetic material"})
    async with transaction(pg_database.store, a) as unit:
        state = await unit.security()
        await state.put("test", "row", value)
        await state.save_bundle(value)
    values = (
        {"address": epoch(value)}
        if table is policy_bundles
        else {"namespace": "test", "key": "row"}
    ) | {"document": b"{}"}
    async with transaction(pg_database.store, b) as unit:
        assert not (await unit.scope.db.execute(select(table))).all()
        await unit.scope.db.execute(insert(table).values(tenant=b.tenant, **values))
        assert (await unit.scope.db.execute(select(table.c.tenant))).scalars().all() == [b.tenant]
    with pytest.raises(DBAPIError):
        async with transaction(pg_database.store, b) as unit:
            await unit.scope.db.execute(insert(table).values(tenant=a.tenant, **values))
    async with transaction(pg_database.store, a, False) as unit:
        assert len((await unit.scope.db.execute(select(table))).all()) == 1


async def test_database_prevents_replacement_of_policy_content(database):
    from sqlalchemy import delete, text, update

    from tests.storage.examples import bind_admin

    ctx = context()
    doc = JsonObject({"rule": "Original"})
    async with transaction(database.store, ctx) as unit:
        address = await (await unit.security()).save_bundle(doc)
    statements = [update(policy_bundles).values(document=b"{}"), delete(policy_bundles)]
    if database.name == "sqlite":
        statements.append(
            text("INSERT OR REPLACE INTO policy_bundles SELECT * FROM policy_bundles")
        )
    for statement in statements:
        with pytest.raises(DBAPIError):
            async with database.admin.begin() as con:
                await bind_admin(con, ctx)
                await con.execute(statement)
    async with transaction(database.store, ctx, False) as unit:
        assert await (await unit.security()).bundle(address) == doc


async def test_mismatched_stored_bytes_are_refused_and_intact_revision_resolves(database):
    ctx = context()
    expected = JsonObject({"rule": "Expected content"})
    address = epoch(expected)
    correct = JsonObject({"rule": "Intact content"})
    async with transaction(database.store, ctx) as unit:
        valid = await (await unit.security()).save_bundle(correct)
        await unit.scope.db.execute(
            insert(policy_bundles).values(tenant=ctx.tenant, address=address, document=b"{}")
        )
    async with transaction(database.store, ctx, False) as unit:
        state = await unit.security()
        with pytest.raises(StorageIntegrity):
            await state.bundle(address)
        assert await state.bundle(valid) == correct
