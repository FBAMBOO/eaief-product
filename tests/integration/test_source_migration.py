from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import insert, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate
from eaief.adapters.storage.schema import policy_bundles, security_state, source_indexes
from tests.storage.examples import bind_admin, context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("AC-22"),
    pytest.mark.case("T-AC22-R"),
]


async def test_populated_wp04_upgrades_without_rewriting_policy_or_identity(database, tmp_path):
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

        def prior(connection):
            config = Config()
            config.set_main_option("script_location", "eaief.adapters.storage:migrations")
            config.attributes["connection"] = connection
            command.upgrade(config, "0002")

        ctx = context()
        values = [
            (policy_bundles, {"address": "original"}),
            (security_state, {"namespace": "role", "key": "reader"}),
        ]
        raw = b'{"rule":"original"}'
        async with engine.begin() as con:
            await con.run_sync(prior)
            await bind_admin(con, ctx)
            for table, key in values:
                await con.execute(insert(table).values(tenant=ctx.tenant, document=raw, **key))
        assert "0002" in await migrate(engine, "current")
        assert "0007" in await migrate(engine, "upgrade")
        assert "No new upgrade operations" in await migrate(engine, "check")
        async with engine.begin() as con:
            await bind_admin(con, ctx)
            for table, key in values:
                assert dict((await con.execute(select(table))).mappings().one()) == dict(
                    key, tenant=ctx.tenant, document=raw
                )
            for table in source_indexes.values():
                assert (await con.execute(select(table))).all() == []
    finally:
        await engine.dispose()
        if database.name == "postgres":
            async with database.admin.begin() as con:
                await con.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
