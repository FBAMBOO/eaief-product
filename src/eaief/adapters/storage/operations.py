"""Installed migration and audit operations exposed through the composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from io import StringIO
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from eaief.kernel.clock import Clock, SystemClock
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import ConfigurationError, StorageError
from eaief.ports import transaction

from . import SQLStore
from .connection import connection_errors, database_engine


async def migrate(engine: AsyncEngine, action: str) -> str:
    """Upgrade, inspect the revision, or compare the live schema with the adapter metadata."""
    output = StringIO()

    def run(connection: Connection) -> None:
        if connection.dialect.name == "postgresql":
            from .postgres import require_supported_version

            require_supported_version(connection.dialect.server_version_info)
        config = Config(stdout=output)
        config.set_main_option("script_location", "eaief.adapters.storage:migrations")
        config.attributes["connection"] = connection
        if action == "upgrade":
            command.upgrade(config, "head")
            command.current(config)
        elif action == "current":
            command.current(config)
        elif action == "check":
            command.check(config)
        else:
            raise ConfigurationError("Unknown migration operation.")

    try:
        async with connection_errors(), engine.begin() as connection:
            if engine.dialect.name == "sqlite" and action == "upgrade":
                if (
                    await connection.exec_driver_sql("PRAGMA journal_mode=WAL")
                ).scalar_one() != "wal":
                    raise ConfigurationError("SQLite storage requires a file-backed WAL database.")
                await connection.exec_driver_sql("BEGIN IMMEDIATE")
            await connection.run_sync(run)
    except CommandError as error:
        raise StorageError(
            "Migration check failed. Check for pending revisions or model changes."
        ) from error
    return output.getvalue().strip()


@asynccontextmanager
async def operator_store(database: str, clock: Clock) -> AsyncIterator[SQLStore]:
    """Open the operator-selected database for one bounded application operation."""
    from sqlalchemy.engine import URL

    async with connection_errors():
        engine = database_engine(
            database
            if "://" in database
            else URL.create("sqlite", database=str(Path(database).resolve()))
        )
    try:
        yield SQLStore(engine, clock)
    finally:
        async with connection_errors():
            await engine.dispose()


async def operate(action: str, database: str, tenant: str | None) -> str:
    """Run an operator command and always dispose its engine."""
    async with operator_store(database, SystemClock()) as store:
        if action != "verify":
            return await migrate(store.engine, action)
        if tenant is None:
            raise ConfigurationError("Audit verification needs a tenant.")
        correlation = str(uuid4())
        context = RequestContext(
            tenant,
            "audit-verifier",
            frozenset(),
            {},
            "audit verification",
            correlation,
            correlation,
            ControlMode.EAIEF_CONTROLLED,
        )
        async with transaction(store, context, write=False) as unit:
            count = await (await unit.audit()).verify()
        return f"Verified {count} audit records."
