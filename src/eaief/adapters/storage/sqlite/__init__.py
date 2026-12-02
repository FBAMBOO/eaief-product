"""File-backed WAL transactions on SQLite."""

from sqlalchemy.ext.asyncio import AsyncConnection

from eaief.kernel.errors import ConfigurationError


async def bind_context(connection: AsyncConnection, write: bool, timeout_ms: int) -> None:
    """Configure each physical connection before beginning a read snapshot or bounded writer."""
    # PRAGMA does not accept bind placeholders. SQLAlchemy passes the validated timeout to sqlite3
    # at connect time. Verify the effective value without interpolating any configuration into SQL.
    if (await connection.exec_driver_sql("PRAGMA busy_timeout")).scalar_one() != timeout_ms:
        raise ConfigurationError("The SQLite busy timeout differs from the configured value.")
    await connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    if (await connection.exec_driver_sql("PRAGMA journal_mode")).scalar_one() != "wal":
        raise ConfigurationError("Migrate a file-backed SQLite database with WAL before use.")
    await connection.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
