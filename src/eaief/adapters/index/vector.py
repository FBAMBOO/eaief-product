"""Check native availability and rank binary32 vectors on an exact common grid."""

import importlib
import importlib.util
import json
import sqlite3
from math import ldexp, sqrt
from struct import iter_unpack

import anyio
from sqlalchemy import text

from eaief.adapters.storage.connection import Scope
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.ports.ranking import vector_bytes


async def native_vector_available(scope: Scope) -> bool:
    if importlib.util.find_spec("sqlite_vec") is None:
        return False
    db = scope.db
    if db.dialect.name == "postgresql":
        schema = await db.scalar(
            text(
                "SELECT quote_ident(n.nspname) FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='vector' AND has_schema_privilege(n.oid,'USAGE')"
            )
        )
        if not isinstance(schema, str):
            return False
        probe = f"SELECT '[0,0]'::{schema}.vector OPERATOR({schema}.<->) '[3,4]'::{schema}.vector"
        return bool(await db.scalar(text(probe)) == 5.0)
    if not db.info.get("eaief_sqlite_vec"):
        conn = (await db.get_raw_connection()).driver_connection
        if conn is None:
            return False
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
            return False
        db.info["eaief_sqlite_vec"] = True
    return bool(await db.scalar(text("SELECT vec_distance_L2('[0,0]', '[3,4]')")) == 5.0)


def grid_coordinates(encoded: bytes) -> dict[int, int]:
    """Express each nonzero finite coordinate in exact units of 2**-149."""
    result = {}
    for index, (bits,) in enumerate(iter_unpack("<I", encoded)):
        exponent = (bits >> 23) & 255
        fraction = bits & 0x7FFFFF
        if exponent == 255:
            raise InvalidValue("Embedding coordinates must be finite.")
        magnitude = ((0x800000 | fraction) << (exponent - 1)) if exponent else fraction
        if magnitude:
            result[index] = -magnitude if bits >> 31 else magnitude
    return result


def stored_coordinates(encoded: bytes, dimension: int, postgres: bool) -> dict[int, int]:
    """Decode coordinates only. Eligibility and ordering are evaluated afresh on every query."""
    if postgres:
        encoded = vector_bytes(tuple(json.loads(encoded)), dimension)
    return grid_coordinates(encoded)


def squared_distance(needle: dict[int, int], needle_norm: int, stored: dict[int, int]) -> int:
    """Start with the query norm and account for each nonzero stored coordinate."""
    return needle_norm + sum(value * (value - 2 * needle.get(i, 0)) for i, value in stored.items())


def vector_score(squared: int) -> float:
    return 1.0 / (1.0 + ldexp(sqrt(squared), -149))
