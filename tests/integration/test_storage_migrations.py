import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path

import pytest
from click.testing import CliRunner

from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate
from eaief.cli import main
from eaief.kernel.errors import ConfigurationError, StorageError
from tests.storage.examples import context
from tests.storage.fixtures import copy_empty_sqlite

pytestmark = [
    pytest.mark.integration,
    pytest.mark.ac("WP03-A6"),
    pytest.mark.case("installed-migrations"),
]


@pytest.mark.anyio
async def test_migrated_sqlite_copies_keep_the_schema_and_isolate_writes(migrated_sqlite, tmp_path):
    template = await migrated_sqlite()
    first, second = tmp_path / "first.sqlite", tmp_path / "second.sqlite"
    copy_empty_sqlite(template, first)
    schema = "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
    with closing(sqlite3.connect(first)) as con:
        original = con.execute(schema).fetchall()
        revision = con.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision and con.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        con.execute("CREATE TABLE workshop_marker (name TEXT)")
        con.execute("INSERT INTO workshop_marker VALUES ('First copy')")
        con.commit()
        assert con.execute("SELECT name FROM workshop_marker").fetchone() == ("First copy",)

    copy_empty_sqlite(template, second)
    for path in (template, second):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as con:
            assert con.execute(schema).fetchall() == original
            assert con.execute("SELECT version_num FROM alembic_version").fetchone() == revision
            assert con.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)


@pytest.mark.anyio
async def test_upgrade_current_and_metadata_drift(database):
    assert "0009" in await migrate(database.admin, "current")
    assert "0009" in await migrate(database.admin, "upgrade")
    assert "No new upgrade operations" in await migrate(database.admin, "check")
    async with database.admin.begin() as con:
        await con.exec_driver_sql("ALTER TABLE revisions ADD COLUMN unexpected TEXT")
    with pytest.raises(StorageError, match="pending"):
        await migrate(database.admin, "check")
    async with database.admin.begin() as con:
        await con.exec_driver_sql("ALTER TABLE revisions DROP COLUMN unexpected")
    assert "No new upgrade operations" in await migrate(database.admin, "check")


def test_cli_uses_installed_migrations_and_reports_pending_schema(tmp_path):
    env = {"EAIEF_DATABASE_URL": str(tmp_path / "from-wheel.sqlite")}
    for args, code, text in [
        (["migrate", "check"], 1, "storage-error"),
        (["migrate", "upgrade"], 0, "0009"),
        (["migrate", "current"], 0, "0009"),
        (["migrate", "check"], 0, "No new upgrade operations"),
        (["audit", "verify", "--tenant", context().tenant], 0, "Verified 0"),
    ]:
        observed = CliRunner().invoke(main, args, env=env)
        assert observed.exit_code == code and text in observed.output, observed.output


@pytest.mark.anyio
@pytest.mark.postgres
async def test_installed_cli_checks_the_migrated_postgres_schema(pg_database):
    import os
    import sysconfig

    import anyio
    from sqlalchemy import text
    from sqlalchemy.engine import URL

    async with pg_database.admin.connect() as connection:
        schema = await connection.scalar(text("SELECT current_schema()"))
    # asyncpg accepts connection startup settings in its DSN. Use the fixture schema on
    # the CLI's separate connection without changing a shared role's or database's defaults.
    settings = URL.create("postgresql", query={"search_path": schema})
    url = pg_database.admin.url.update_query_dict({"dsn": str(settings)})
    cli = Path(sysconfig.get_path("scripts")) / ("eaief.exe" if os.name == "nt" else "eaief")
    result = await anyio.run_process(
        [cli, "migrate", "check"],
        env={**os.environ, "EAIEF_DATABASE_URL": url.render_as_string(hide_password=False)},
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8")
    assert b"No new upgrade operations" in result.stdout


def test_unopenable_sqlite_file_preserves_driver_error_and_redacts_cli_problem(tmp_path):
    import sqlite3

    import anyio
    from sqlalchemy.exc import OperationalError

    from eaief.adapters.storage.operations import operate

    parent = tmp_path / "private-synthetic-location"
    parent.write_text("An ordinary file.", encoding="utf-8")
    database = str(parent / "store.sqlite")
    with pytest.raises(StorageError) as refused:
        anyio.run(operate, "upgrade", database, None)
    driver = refused.value.__cause__
    assert isinstance(driver, OperationalError)
    assert driver.orig.sqlite_errorcode & 255 == sqlite3.SQLITE_CANTOPEN
    assert parent.name not in str(refused.value.problem_details())
    result = CliRunner().invoke(main, ["migrate", "upgrade", "--database", database])
    assert result.exit_code == 1 and "storage-error" in result.output
    assert parent.name not in result.output and "Traceback" not in result.output

    parent.unlink()
    parent.mkdir()
    assert "0009" in anyio.run(operate, "upgrade", database, None)
    assert "No new upgrade operations" in anyio.run(operate, "check", database, None)


@pytest.mark.anyio
async def test_storage_configuration_refuses_unsupported_driver_and_non_wal(
    tmp_path, anyio_backend
):
    with pytest.raises(ConfigurationError):
        database_engine("unknown://")
    with pytest.raises(ConfigurationError):
        database_engine("sqlite://", timeout_ms=0)
    engine = database_engine("sqlite://")
    try:
        with pytest.raises(ConfigurationError, match="file-backed"):
            await migrate(engine, "upgrade")
    finally:
        await engine.dispose()


def test_coverage_omissions_remain_empty():
    config = tomllib.loads(
        (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    )
    coverage = config["tool"]["coverage"]
    assert not coverage["run"].get("omit") and not coverage["report"].get("omit")
    workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text(
        encoding="utf-8"
    )
    assert "--omit" not in workflow
    assert "*/eaief/adapters/storage/postgres/*" in workflow and "--fail-under=85" in workflow


def test_postgres_version_guard_accepts_minimum_and_later_majors():
    from eaief.adapters.storage.postgres import require_supported_version

    for version in ((13, 99), ("unknown",), None):
        with pytest.raises(ConfigurationError):
            require_supported_version(version)
    for version in ((14,), (18, 1), (25, "beta")):
        require_supported_version(version)
