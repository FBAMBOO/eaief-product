"""Upgrade populated WP-05 indexes to the catalogue schema without rewriting their bytes."""

from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import insert, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate
from eaief.adapters.storage.schema import catalogue_indexes, source_indexes
from tests.storage.examples import bind_admin, context

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-22"),
    pytest.mark.case("T-AC22-R"),
]


async def test_populated_wp05_upgrades_with_original_source_and_cursor_bytes(database, tmp_path):
    namespace = "prior_" + uuid4().hex
    if database.name == "postgres":
        async with database.admin.begin() as con:
            await con.exec_driver_sql(f"CREATE SCHEMA {namespace}")
        engine = create_async_engine(
            database.admin.url, connect_args={"server_settings": {"search_path": namespace}}
        )
    else:
        engine = database_engine(URL.create("sqlite", database=str(tmp_path / "prior.sqlite")))
    try:

        def initial(connection):
            cfg = Config()
            cfg.set_main_option("script_location", "eaief.adapters.storage:migrations")
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "0003")

        ctx = context()
        before = {
            "source_views": b'{"snapshot":"pinned"}',
            "ingestion_cursors": b'{"position":"pinned"}',
        }
        async with engine.begin() as con:
            await con.run_sync(initial)
            await bind_admin(con, ctx)
            for name, raw in before.items():
                await con.execute(
                    insert(source_indexes[name]).values(
                        tenant=ctx.tenant, owner="registry", key="original", document=raw
                    )
                )
        assert "0003" in await migrate(engine, "current")
        assert "0008" in await migrate(engine, "upgrade")
        assert "No new upgrade operations" in await migrate(engine, "check")
        async with engine.begin() as con:
            await bind_admin(con, ctx)
            for name, raw in before.items():
                assert (
                    await con.execute(select(source_indexes[name].c.document))
                ).scalar_one() == raw
            for table in catalogue_indexes.values():
                assert (await con.execute(select(table))).all() == []
    finally:
        await engine.dispose()
        if database.name == "postgres":
            async with database.admin.begin() as con:
                await con.exec_driver_sql(f"DROP SCHEMA {namespace} CASCADE")
