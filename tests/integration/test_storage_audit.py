import json

import anyio
import pytest
from click.testing import CliRunner
from sqlalchemy import delete, select, update

from eaief.adapters.storage.schema import audit_entries, audit_heads
from eaief.cli import main
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import StorageConflict, StorageIntegrity
from eaief.ports import transaction
from tests.storage.examples import Examples, bind_admin, context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP03-A5"),
    pytest.mark.case("audit-chain"),
]


async def log_records(db, ctx, n):
    ex = Examples(db.clock, ctx)
    async with transaction(db.store, ctx) as unit:
        log = await unit.audit()
        for _ in range(n):
            _, head = await log.head()
            await log.append(ex.audit(head))
        assert await log.verify() == n


@pytest.mark.parametrize(
    ("damage", "first"),
    [
        ("edited", 2),
        ("deleted", 2),
        ("reordered", 1),
        ("truncated", 3),
        ("head", 3),
    ],
)
async def test_audit_detects_first_damaged_sequence(database, damage, first):
    ctx, other = context(), context("studio")
    await log_records(database, ctx, 3)
    await log_records(database, other, 1)
    async with database.admin.begin() as con:
        await bind_admin(con, ctx)
        query = (
            select(audit_entries.c.wire)
            .where(audit_entries.c.tenant == ctx.tenant)
            .order_by(audit_entries.c.sequence)
        )
        raw = (await con.execute(query)).scalars().all()
        if database.name == "postgres":
            await con.exec_driver_sql(
                "ALTER TABLE audit_entries DISABLE TRIGGER immutable_audit_entries"
            )
        else:
            await con.exec_driver_sql("DROP TRIGGER immutable_audit_entries_UPDATE")
            await con.exec_driver_sql("DROP TRIGGER immutable_audit_entries_DELETE")

        def entry(i):
            return (audit_entries.c.tenant == ctx.tenant, audit_entries.c.sequence == i)

        if damage == "edited":
            edited = json.loads(raw[1]) | {"created_by": "different actor"}
            await con.execute(
                update(audit_entries).where(*entry(2)).values(wire=canonical_json(edited))
            )
        elif damage in {"deleted", "truncated"}:
            await con.execute(delete(audit_entries).where(*entry(first)))
        elif damage == "reordered":
            for sequence, moved in ((1, raw[1]), (2, raw[0])):
                await con.execute(update(audit_entries).where(*entry(sequence)).values(wire=moved))
        else:
            await con.execute(
                update(audit_heads)
                .where(audit_heads.c.tenant == ctx.tenant)
                .values(chain_digest="edited")
            )
    async with transaction(database.store, ctx, write=False) as unit:
        with pytest.raises(StorageIntegrity, match=f"sequence {first}"):
            await (await unit.audit()).verify()
    async with transaction(database.store, other, write=False) as unit:
        assert await (await unit.audit()).verify() == 1
    if database.name == "sqlite":

        def cli(tenant):
            return CliRunner().invoke(
                main, ["audit", "verify", "--database", str(database.path), "--tenant", tenant]
            )

        refused = await anyio.to_thread.run_sync(cli, ctx.tenant)
        passed = await anyio.to_thread.run_sync(cli, other.tenant)
        assert refused.exit_code == 1 and f"sequence {first}" in refused.output
        assert passed.exit_code == 0 and "Verified 1 audit records" in passed.output


async def test_audit_chain_rejects_stale_predecessor(database):
    ctx = context()
    await log_records(database, ctx, 1)
    with pytest.raises(StorageConflict):
        async with transaction(database.store, ctx) as unit:
            await (await unit.audit()).append(Examples(database.clock, ctx).audit(None))
    async with transaction(database.store, ctx, write=False) as unit:
        assert await (await unit.audit()).verify() == 1
