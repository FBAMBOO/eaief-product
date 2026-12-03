from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import insert, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.storage.audit import AuditChain, chain_digest
from eaief.adapters.storage.connection import Scope, database_engine
from eaief.adapters.storage.operations import migrate
from eaief.adapters.storage.records import wire
from eaief.adapters.storage.schema import audit_entries, audit_heads, policy_bundles, security_state
from tests.storage.examples import Examples, bind_admin, context

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-22"),
    pytest.mark.case("T-AC22-P"),
]


async def test_upgrade_populated_wp03_preserves_original_audit_bytes(database, tmp_path):
    ctx = context()
    schema = "prior_" + uuid4().hex
    if database.name == "postgres":
        async with database.admin.begin() as con:
            await con.exec_driver_sql(f"CREATE SCHEMA {schema}")
        engine = create_async_engine(
            database.admin.url, connect_args={"server_settings": {"search_path": schema}}
        )
    else:
        engine = database_engine(URL.create("sqlite", database=str(tmp_path / "prior.sqlite")))
    try:
        async with engine.begin() as con:

            def initial(connection):
                config = Config()
                config.set_main_option("script_location", "eaief.adapters.storage:migrations")
                config.attributes["connection"] = connection
                command.upgrade(config, "0001")

            await con.run_sync(initial)
            await bind_admin(con, ctx)
            old = Examples(database.clock, ctx).audit(None)
            raw = wire(old)
            assert b'"details"' not in raw
            values = {"tenant": ctx.tenant, "sequence": 1, "chain_digest": chain_digest(old, 1)}
            await con.execute(insert(audit_entries).values(**values, wire=raw))
            await con.execute(insert(audit_heads).values(**values))
        assert "0001" in await migrate(engine, "current")
        assert "0004" in await migrate(engine, "upgrade")
        assert "No new upgrade operations" in await migrate(engine, "check")
        async with engine.begin() as con:
            await bind_admin(con, ctx)
            assert await con.scalar(select(audit_entries.c.wire)) == raw
            assert await AuditChain(Scope(con, ctx, database.clock, False, None)).verify() == 1
            for table in (policy_bundles, security_state):
                assert not (await con.execute(select(table))).all()
    finally:
        await engine.dispose()
        if database.name == "postgres":
            async with database.admin.begin() as con:
                await con.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
