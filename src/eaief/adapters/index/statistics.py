"""Refresh only projection statistics through the capability installed in their schema."""

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from eaief.kernel.clock import Clock
from eaief.model import JsonObject, TelemetryPoint


async def refresh_statistics(connection: AsyncConnection, clock: Clock) -> None:
    if connection.dialect.name == "sqlite":
        await connection.exec_driver_sql("ANALYZE index_segments")
        await connection.exec_driver_sql("ANALYZE index_positions")
        return
    # Address the table's actual schema. The optional function takes no arguments and
    # returns void. Its installation script revokes the implicit public EXECUTE grant.
    routine = await connection.scalar(
        text("""
        SELECT pg_catalog.format('%I.%I', n.nspname, p.proname)
          FROM pg_catalog.pg_class c
          JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_catalog.pg_proc p ON p.pronamespace = n.oid
         WHERE c.oid = 'index_segments'::regclass AND p.proname = 'eaief_refresh_index_statistics'
           AND p.pronargs = 0 AND p.prokind = 'f' AND p.prorettype = 'void'::regtype
           AND pg_catalog.has_function_privilege(current_user, p.oid, 'EXECUTE')
    """)
    )
    if routine is None:
        point = TelemetryPoint(
            name="eaief.retrieval.statistics.skipped",
            time=clock.now(),
            attributes=JsonObject({"reason": "capability_unavailable", "store": "postgresql"}),
        )
        logging.getLogger("eaief.telemetry").info("%s", point.model_dump_json(exclude_none=True))
        return
    await connection.exec_driver_sql(f"SELECT {routine}()")
