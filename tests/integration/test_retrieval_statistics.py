"""Exercise the optional statistics grant using synthetic tables and the restricted role."""

import json

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from eaief.adapters.index.statistics import refresh_statistics
from tests.retrieval.statistics import application_role, install_statistics

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.postgres,
    pytest.mark.ac("WP07-A5"),
    pytest.mark.case("projection-statistics"),
]


async def test_statistics_capability_needs_no_table_access_and_skips_when_absent(
    pg_database, caplog
):
    db = pg_database
    role = await application_role(db)
    async with db.store.engine.begin() as app:
        with caplog.at_level("INFO", logger="eaief.telemetry"):
            await refresh_statistics(app, db.clock)
        points = [
            json.loads(record.getMessage())
            for record in caplog.records
            if record.name == "eaief.telemetry"
        ]
        assert any(
            p["name"] == "eaief.retrieval.statistics.skipped"
            and p["attributes"]["reason"] == "capability_unavailable"
            for p in points
        )
    await install_statistics(db)
    async with db.admin.begin() as owner:
        schema = await owner.scalar(text("SELECT quote_ident(current_schema())"))
        # Isolate the capability from the application's normal data privileges.
        await owner.exec_driver_sql(
            f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA {schema} FROM {role}"
        )
    async with db.store.engine.begin() as app:
        assert await app.scalar(
            text("SELECT has_function_privilege('eaief_refresh_index_statistics()', 'EXECUTE')")
        )
        assert not await app.scalar(
            text("""SELECT bool_or(has_any_column_privilege(c.oid, 'SELECT,INSERT,UPDATE') OR has_table_privilege(c.oid, 'DELETE,TRUNCATE'))
                          FROM pg_class c WHERE c.relnamespace=current_schema()::regnamespace AND c.relkind='r'""")
        )
        for statement in (
            "SELECT * FROM index_segments LIMIT 0",
            "DELETE FROM index_segments WHERE false",
        ):
            with pytest.raises(DBAPIError) as denied:
                async with app.begin_nested():
                    await app.exec_driver_sql(statement)
            assert denied.value.orig.sqlstate == "42501"
        await refresh_statistics(app, db.clock)
        assert (
            await app.scalar(
                text("""SELECT count(*) FROM pg_class WHERE relnamespace=current_schema()::regnamespace
                              AND relname IN ('index_segments','index_postings','index_positions') AND reltuples >= 0""")
            )
            == 3
        )
