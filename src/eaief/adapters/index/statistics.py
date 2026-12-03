"""Planner maintenance on the projection tables. Neither role reads tenant content here."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from eaief.kernel.errors import ConfigurationError


async def refresh_statistics(connection: AsyncConnection, operator: AsyncEngine | None) -> None:
    if connection.dialect.name == "sqlite":
        await connection.exec_driver_sql("ANALYZE index_segments")
        await connection.exec_driver_sql("ANALYZE index_positions")
        return
    if operator is None or operator.dialect.name != "postgresql":
        raise ConfigurationError("Configure a PostgreSQL projection statistics connection.")
    # Checking the relation addresses prevents a maintenance connection with a different
    # search path from analysing some other application's projections.
    location = text("""
        SELECT current_database(), current_schema(), 'index_segments'::regclass::oid,
               'index_postings'::regclass::oid, 'index_positions'::regclass::oid
    """)
    expected = (await connection.execute(location)).one()
    async with operator.begin() as maintainer:
        if (await maintainer.execute(location)).one() != expected:
            raise ConfigurationError("The statistics connection must address the same projections.")
        # Relation ownership works on every supported version, including PostgreSQL 14.
        # ANALYZE normally emits only a warning when its caller lacks permission.
        permitted = await maintainer.scalar(
            text("""
            SELECT bool_and(pg_has_role(current_user, relowner, 'USAGE'))
              FROM pg_class WHERE oid IN ('index_segments'::regclass, 'index_postings'::regclass,
                                          'index_positions'::regclass)
        """)
        )
        if not permitted:
            raise ConfigurationError("The statistics connection must own the projection tables.")
        await maintainer.exec_driver_sql("ANALYZE index_segments, index_postings, index_positions")
