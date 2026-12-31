"""Read a configured relation with a single bounded, identifier-quoted SQLAlchemy SELECT."""

import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from time import monotonic
from typing import Any

import anyio
from pydantic import Field, JsonValue, model_validator
from sqlalchemy import Connection, RowMapping, Select, column, create_engine, select, table, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.sql import quoted_name

from eaief.adapters.storage.connection import dispose_engine, driver_module
from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import DeliveryFailed, InvalidValue, StorageError
from eaief.kernel.source_errors import SourceRefused, SourceRule
from eaief.model import JsonObject
from eaief.ports.source_manifest import Capture
from eaief.ports.source_runtime import SourceBinding

from .base import Inventory, Options, SnapshotConnector


class SQLOptions(Options):
    relation: str
    namespace: str | None = None
    columns: list[str]
    key: str
    watermark: str
    deleted: str
    content_column: str | None = None
    media_type_column: str | None = None
    timeout_ms: int = Field(default=5000, gt=0, le=120000)

    @model_validator(mode="after")
    def identifiers(self) -> "SQLOptions":
        names = [self.relation, *self.columns, *([self.namespace] if self.namespace else [])]
        if (
            not all(name.isascii() and name.isidentifier() for name in names)
            or bool(self.content_column) != bool(self.media_type_column)
            or any(
                n not in self.columns
                for n in (self.content_column, self.media_type_column)
                if n is not None
            )
            or len(set(self.columns)) != len(self.columns)
            or not {self.key, self.watermark, self.deleted} <= set(self.columns)
        ):
            raise ValueError("Configure simple relation and column identifiers.")
        return self


class SQLConnector(SnapshotConnector):
    """Read changed rows by an integer watermark and explicit deletion marker."""

    name = "sql"
    uses_previous = True

    def __init__(self, options: SQLOptions, binding: SourceBinding) -> None:
        super().__init__(options, binding)
        self.sql = options

    async def _address(self) -> URL:
        url = make_url(await self.binding.secret("database"))
        if url.get_backend_name() == "sqlite":
            if not url.database or url.database == ":memory:":
                raise InvalidValue("Configure a persistent SQLite source.")
            driver = (
                "sqlite+pysqlite" if url.drivername == "sqlite+pysqlite" else "sqlite+aiosqlite"
            )
            return URL.create(
                driver,
                database=Path(url.database).resolve().as_uri(),
                query={"mode": "ro", "uri": "true"},
            )
        if url.drivername == "postgresql":
            return url.set(drivername="postgresql+asyncpg")
        return url

    @asynccontextmanager
    async def _async_reader(self, url: URL) -> AsyncIterator[AsyncConnection]:
        dialect = url.get_backend_name()
        engine = create_async_engine(url, hide_parameters=True, **driver_module(url))
        try:
            with anyio.fail_after(self.sql.timeout_ms / 1000):
                async with engine.connect() as con, con.begin():
                    if dialect == "sqlite":
                        await con.exec_driver_sql("PRAGMA query_only=ON")
                        await con.exec_driver_sql("PRAGMA trusted_schema=OFF")
                        await con.exec_driver_sql("BEGIN")
                        driver = (await con.get_raw_connection()).driver_connection
                        if driver is None:
                            raise InvalidValue("SQLite driver is unavailable.")
                        deadline = monotonic() + self.sql.timeout_ms / 1000
                        await driver.set_progress_handler(
                            lambda: int(monotonic() >= deadline), 1000
                        )
                    else:
                        await con.exec_driver_sql("SET TRANSACTION READ ONLY")
                        if dialect == "postgresql":
                            await con.execute(
                                text("SELECT set_config('statement_timeout', :limit, true)"),
                                {"limit": str(self.sql.timeout_ms)},
                            )
                    yield con
        finally:
            await dispose_engine(engine)

    @asynccontextmanager
    async def read_connection(self) -> AsyncIterator[AsyncConnection]:
        """Open the configured asynchronous connection with the same read-only controls as capture."""
        async with self._async_reader(await self._address()) as connection:
            yield connection

    def _sync_rows(
        self, url: URL, query: Select[tuple[Any, ...]], observe: Callable[[RowMapping], None]
    ) -> None:
        engine = create_engine(url, hide_parameters=True)
        try:
            with engine.begin() as con:
                self._protect_sync(con)
                with con.execute(query) as rows:
                    for row in rows.mappings():
                        observe(row)
        finally:
            engine.dispose()

    def _protect_sync(self, con: Connection) -> None:
        dialect = con.dialect.name
        driver = con.connection.driver_connection
        if dialect == "sqlite" and isinstance(driver, sqlite3.Connection):
            con.exec_driver_sql("PRAGMA query_only=ON")
            con.exec_driver_sql("PRAGMA trusted_schema=OFF")
            con.exec_driver_sql("BEGIN")
            deadline = monotonic() + self.sql.timeout_ms / 1000
            driver.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
            return
        con.exec_driver_sql("SET TRANSACTION READ ONLY")
        if dialect == "postgresql":
            con.execute(
                text("SELECT set_config('statement_timeout', :limit, true)"),
                {"limit": str(self.sql.timeout_ms)},
            )
        elif dialect == "mysql":
            con.exec_driver_sql(f"SET SESSION max_execution_time={self.sql.timeout_ms}")
        elif dialect == "mariadb":
            con.exec_driver_sql(f"SET SESSION max_statement_time={self.sql.timeout_ms / 1000}")
        elif driver is not None and hasattr(driver, "call_timeout"):
            driver.call_timeout = self.sql.timeout_ms
        else:
            # Synchronous DBAPI calls cannot be cancelled portably by the Python task.
            raise InvalidValue("This driver has no supported statement timeout.")

    async def capture(self, context: RequestContext, previous: Capture | None) -> Capture:
        options = self.sql
        relation = table(
            quoted_name(options.relation, True),
            *(column(quoted_name(n, True)) for n in options.columns),
            schema=quoted_name(options.namespace, True) if options.namespace else None,
        )
        watermark = relation.c[options.watermark]
        prior = previous.metadata.unpack().get("watermark") if previous else None
        query = (
            select(*relation.c)
            .order_by(watermark, relation.c[options.key])
            .limit(options.max_records + 1)
        )
        if type(prior) is int:
            query = query.where(watermark >= prior)
        query = query.execution_options(yield_per=1)
        result = Inventory(options)
        seen: set[str] = set()
        high = prior if type(prior) is int else None
        count = 0

        def observe(row: RowMapping) -> None:
            nonlocal high, count
            count += 1
            if count > options.max_records:
                raise SourceRefused(SourceRule.MAX_RECORDS)
            key, mark, deleted = row[options.key], row[options.watermark], row[options.deleted]
            locator = (
                options.relation + "/" + str(key)
                if type(key) in (int, str)
                else f"~refused/sql/{count}"
            )
            safe_key = result.key(locator)
            duplicate = safe_key in seen
            seen.add(safe_key)
            if type(mark) is int:
                high = mark
            if (
                type(key) not in (int, str)
                or type(mark) is not int
                or deleted not in (0, 1)
                or duplicate
            ):
                result.refuse(
                    locator,
                    "application/json",
                    "duplicate_locator" if duplicate else "invalid_record",
                )
            elif not deleted:
                self._row(result, locator, row)

        try:
            address = await self._address()
            if address.get_dialect().is_async:
                async with (
                    self._async_reader(address) as connection,
                    connection.stream(query) as rows,
                ):
                    async for row in rows.mappings():
                        observe(row)
            else:
                with anyio.fail_after(options.timeout_ms / 1000):
                    await anyio.to_thread.run_sync(self._sync_rows, address, query, observe)
        except (SQLAlchemyError, StorageError, ValueError, OSError, TimeoutError, sqlite3.Error):
            pass
        else:
            if previous:
                for locator, item in previous.items.items():
                    if locator not in seen:
                        result.restore(item)
            return result.finish(metadata=JsonObject({"watermark": high}))
        raise DeliveryFailed("The read-only SQL source could not be read.")

    def _row(self, inventory: Inventory, locator: str, row: RowMapping) -> None:
        if self.sql.content_column and self.sql.media_type_column:
            value, media = row[self.sql.content_column], row[self.sql.media_type_column]
            if isinstance(value, (str, bytes)) and isinstance(media, str) and media.strip():
                try:
                    raw = value.encode("utf-8") if isinstance(value, str) else value
                except UnicodeError:
                    inventory.refuse(locator, media, "undecodable")
                else:
                    inventory.add(locator, media, raw)
            else:
                inventory.refuse(locator, "application/octet-stream", "invalid_record")
            return
        payload: dict[str, JsonValue] = {
            n: str(row[n]) if isinstance(row[n], (Decimal, date)) else row[n]
            for n in self.sql.columns
        }
        try:
            raw = canonical_json(payload)
        except (InvalidValue, TypeError):
            inventory.refuse(locator, "application/json", "invalid_record")
        else:
            inventory.add(locator, "application/json", raw)
