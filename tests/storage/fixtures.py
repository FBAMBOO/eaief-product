"""Disposable, separately owned databases for the shared behavioral suite."""

import importlib.util
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate, operate
from eaief.kernel.clock import ControllableClock


def unavailable(reason):
    if os.environ.get("EAIEF_TEST_REQUIRE_POSTGRES") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


@pytest.fixture(scope="session")
def pg_urls(tmp_path_factory):
    admin = os.environ.get("EAIEF_TEST_PG_ADMIN")
    application = os.environ.get("EAIEF_TEST_PG_APP")
    if bool(admin) != bool(application):
        pytest.fail("Supply both administrative and application test DSNs.")
    if importlib.util.find_spec("asyncpg") is None:
        if admin:
            pytest.fail("An explicit PostgreSQL test DSN requires the postgres extra.")
        unavailable(
            "PostgreSQL driver unavailable. Install the postgres extra for container tests."
        )
    if admin:
        yield make_url(admin), make_url(application)
        return
    if shutil.which("docker") is None:
        unavailable("No PostgreSQL test DSNs or Docker executable.")
    probe = subprocess.run(["docker", "compose", "version"], capture_output=True)
    daemon = subprocess.run(["docker", "info"], capture_output=True)
    if probe.returncode or daemon.returncode:
        unavailable("No PostgreSQL test DSNs or available Docker Compose runtime.")

    root = tmp_path_factory.mktemp("postgres")
    project = "eaief-" + uuid4().hex
    owner = "fixture_owner"
    app = "fixture_application"
    migrator = "fixture_migrator"
    secret = secrets.token_hex(24)
    version = os.environ.get("EAIEF_TEST_PG_MAJOR", "19")
    assert version.isdecimal()
    vector = os.environ.get("EAIEF_TEST_VECTOR") == "postgres"
    if vector and version != "19":
        pytest.fail("The vector conformance cell uses PostgreSQL 19.")
    extension_setup = "CREATE EXTENSION vector;" if vector else ""
    service = {
        "image": "pgvector/pgvector:0.8.7-pg19-trixie" if vector else "postgres:" + version,
        "ports": ["127.0.0.1::5432"],
        "environment": {"POSTGRES_USER": owner, "POSTGRES_PASSWORD": secret},
        "healthcheck": {
            "test": ["CMD", "pg_isready", "-h", "127.0.0.1", "-U", owner],
            "interval": "1s",
            "timeout": "5s",
            "retries": 60,
        },
    }
    config = root / "compose.json"
    config.write_text(json.dumps({"services": {"db": service}}), encoding="utf-8")
    cli = ["docker", "compose", "-p", project, "-f", str(config)]
    try:
        subprocess.run(
            [*cli, "up", "-d", "--wait", "--wait-timeout", "120"],
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=240,
        )
        # A local disposable password travels on stdin, outside the checkout and command line.
        subprocess.run(
            [*cli, "exec", "-T", "db", "psql", "-Xq", "-v", "ON_ERROR_STOP=1", "-U", owner],
            input=(
                f"CREATE ROLE {app} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{secret}';"
                f"CREATE ROLE {migrator} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{secret}';"
                f"GRANT CREATE ON DATABASE {owner} TO {migrator};"
                f"{extension_setup}"
            ),
            encoding="utf-8",
            check=True,
            stdout=subprocess.DEVNULL,
        )
        port = (
            subprocess.check_output([*cli, "port", "db", "5432"], encoding="utf-8")
            .strip()
            .rsplit(":", 1)[1]
        )
        address = URL.create(
            "postgresql+asyncpg",
            username=owner,
            password=secret,
            host="127.0.0.1",
            port=int(port),
            database=owner,
        )
        yield address.set(username=migrator), address.set(username=app)
    finally:
        subprocess.run([*cli, "down", "--volumes", "--remove-orphans"], check=True, timeout=60)
        config.unlink(missing_ok=True)


@dataclass
class Database:
    name: str
    store: SQLStore
    admin: object
    clock: ControllableClock
    path: object = None


@pytest.fixture(scope="session")
def migrated_sqlite(tmp_path_factory):
    """Prepare the empty source on the first SQLite case in this worker."""
    template = None

    async def prepare():
        nonlocal template
        if template is None:
            path = tmp_path_factory.mktemp("sqlite-template") / "empty.sqlite"
            await operate("upgrade", str(path), None)
            template = path
        return template

    return prepare


def copy_empty_sqlite(template, path):
    with (
        closing(sqlite3.connect(template.as_uri() + "?mode=ro", uri=True)) as source,
        closing(sqlite3.connect(path)) as target,
    ):
        source.backup(target)


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
async def database(request, tmp_path, anyio_backend, migrated_sqlite):
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    if request.param == "sqlite":
        path = tmp_path / "store.sqlite"
        copy_empty_sqlite(await migrated_sqlite(), path)
        engine = database_engine(URL.create("sqlite", database=str(path)))
        try:
            async with engine.connect() as con:
                assert (await con.exec_driver_sql("PRAGMA journal_mode")).scalar_one() == "wal"
            yield Database("sqlite", SQLStore(engine, clock), engine, clock, path)
        finally:
            await engine.dispose()
        return
    async for db in postgres_database(request.getfixturevalue("pg_urls"), clock):
        yield db


@pytest.fixture
async def pg_database(pg_urls, anyio_backend):
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    async for db in postgres_database(pg_urls, clock):
        yield db


async def postgres_database(addresses, clock):
    owner_url, application_url = addresses
    namespace = "test_" + uuid4().hex
    owner = database_engine(owner_url)
    args = {"server_settings": {"search_path": namespace}}
    admin = create_async_engine(owner_url.set(drivername="postgresql+asyncpg"), connect_args=args)
    app = create_async_engine(
        application_url.set(drivername="postgresql+asyncpg"), connect_args=args
    )
    try:
        async with owner.begin() as con:
            await con.exec_driver_sql(f"CREATE SCHEMA {namespace}")
        await migrate(admin, "upgrade")
        async with admin.begin() as con:
            # The PostgreSQL parser cannot bind identifiers. Quote the configured role on the server.
            role = await con.scalar(
                text("SELECT quote_ident(:name)"), {"name": application_url.username}
            )
            await con.exec_driver_sql(f"GRANT USAGE ON SCHEMA {namespace} TO {role}")
            await con.exec_driver_sql(
                "GRANT EXECUTE ON FUNCTION eaief_bind_tenant(text), "
                f"eaief_bind_tenant_snapshot(text), eaief_current_tenant() TO {role}"
            )
            from eaief.adapters.storage.schema import (
                budget_indexes,
                catalogue_indexes,
                context_indexes,
                delivery_indexes,
                knowledge_indexes,
                retrieval_indexes,
                source_indexes,
            )

            append_only = (
                "revisions",
                "audit_entries",
                "request_bindings",
                "policy_bundles",
                "catalogue_bindings",
                "catalogue_records",
                "context_packages",
                "context_reference_links",
                *delivery_indexes,
                "action_links",
                "workflow_steps",
                "knowledge_dependencies",
                "knowledge_reviews",
                "knowledge_feedback",
                "knowledge_stops",
            )
            projections = [
                name for name in (*source_indexes, *catalogue_indexes) if name not in append_only
            ]
            mutable = [
                "leases",
                "outbox",
                "audit_heads",
                "security_state",
                "action_recovery",
                "workflow_work",
                *[name for name in knowledge_indexes if name not in append_only],
                *projections,
                *budget_indexes,
                *[name for name in context_indexes if name not in append_only],
            ]
            for privileges, tables in (
                ("SELECT, INSERT", append_only),
                ("SELECT, INSERT, UPDATE", mutable),
                ("SELECT, INSERT, UPDATE, DELETE", retrieval_indexes),
            ):
                await con.exec_driver_sql(f"GRANT {privileges} ON {', '.join(tables)} TO {role}")
            await con.exec_driver_sql(f"GRANT DELETE ON leases TO {role}")
        yield Database("postgres", SQLStore(app, clock), admin, clock)
    finally:
        await app.dispose()
        await admin.dispose()
        async with owner.begin() as con:
            await con.exec_driver_sql(f"DROP SCHEMA IF EXISTS {namespace} CASCADE")
        await owner.dispose()
