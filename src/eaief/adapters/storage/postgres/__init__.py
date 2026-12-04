"""PostgreSQL connection safeguards. SQLAlchemy loads asyncpg only for PostgreSQL URLs."""

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from eaief.kernel.errors import ConfigurationError, SnapshotConflict

from ..schema import metadata


def require_supported_version(version: tuple[int | str, ...] | None) -> None:
    """Refuse unknown or older server versions before reading or migrating store tables."""
    if not version or not isinstance(version[0], int) or version[0] < 14:
        raise ConfigurationError("PostgreSQL storage requires server version 14 or later.")


async def bind_context(
    connection: AsyncConnection, tenant: str, write: bool, *, snapshot: bool = False
) -> None:
    """Refuse unsafe database roles before binding a transaction to its caller."""
    require_supported_version(connection.dialect.server_version_info)
    if snapshot:
        await connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
    safe = await connection.scalar(
        text("""
        SELECT NOT (
            r.rolsuper OR r.rolbypassrls OR r.rolcreaterole
            OR has_schema_privilege(current_schema(), 'CREATE')
            OR has_table_privilege('transaction_scope', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
            OR EXISTS (
                SELECT FROM pg_class c
                WHERE c.relnamespace = current_schema()::regnamespace
                  AND c.relname::text = ANY(CAST(:tables AS text[])) AND (
                    pg_has_role(r.oid, c.relowner, 'MEMBER')
                    OR has_table_privilege(c.oid, 'TRUNCATE')
                    OR NOT (c.relrowsecurity AND c.relforcerowsecurity)
                  )
            )
        ) FROM pg_roles r WHERE r.rolname = current_user
    """),
        {"tables": list(metadata.tables)},
    )
    if not safe:
        raise ConfigurationError("Use a restricted application role and a dedicated RLS schema.")
    # Writers serialize sequence allocation and effects. Readers share a consistent view
    # across their statements while the tenant's port writers wait for commit.
    statement = (
        "SELECT pg_advisory_xact_lock(hashtextextended(:tenant, 0))"
        if write
        else "SELECT pg_advisory_xact_lock_shared(hashtextextended(:tenant, 0))"
    )
    if not snapshot:
        await connection.execute(text(statement), {"tenant": tenant})
    try:
        bind = (
            "SELECT eaief_bind_tenant_snapshot(:tenant)"
            if snapshot
            else "SELECT eaief_bind_tenant(:tenant)"
        )
        await connection.execute(text(bind), {"tenant": tenant})
    except DBAPIError as error:
        # Preserve bounded recovery for a serialization failure while opening a snapshot.
        if snapshot and getattr(error.orig, "sqlstate", None) == "40001":
            raise SnapshotConflict(
                "The tenant binding changed while opening a snapshot."
            ) from error
        raise
