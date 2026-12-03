"""Resolve optional native scalar functions without loading caller-supplied library paths."""

import importlib
import importlib.util
import sqlite3

import anyio
from sqlalchemy import text

from eaief.adapters.storage.connection import Scope
from eaief.kernel.errors import ConfigurationError


async def distance_expression(scope: Scope) -> str | None:
    if importlib.util.find_spec("sqlite_vec") is None:
        return None
    db = scope.db
    if db.dialect.name == "postgresql":
        schema = await db.scalar(
            text(
                "SELECT quote_ident(n.nspname) FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='vector' AND has_schema_privilege(n.oid,'USAGE')"
            )
        )
        if not isinstance(schema, str):
            return None
        return f"CAST(convert_from(embedding, 'UTF8') AS {schema}.vector) OPERATOR({schema}.<->) CAST(:needle AS {schema}.vector)"
    if not db.info.get("eaief_sqlite_vec"):
        conn = (await db.get_raw_connection()).driver_connection
        if conn is None:
            return None
        try:
            # The worker must finish restoring its connection even if the query is cancelled.
            with anyio.CancelScope(shield=True):
                await conn.enable_load_extension(True)
                try:
                    await conn.load_extension(importlib.import_module("sqlite_vec").loadable_path())
                finally:
                    try:
                        await conn.enable_load_extension(False)
                    except (sqlite3.Error, AttributeError, OSError) as error:
                        await db.invalidate()
                        raise ConfigurationError(
                            "The SQLite extension loader could not be disabled."
                        ) from error
        except (sqlite3.Error, AttributeError, OSError):
            return None
        db.info["eaief_sqlite_vec"] = True
    return "vec_distance_L2(embedding, :needle)"
