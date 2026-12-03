"""Run migrations on the connection and transaction supplied by the operator."""

from alembic import context
from sqlalchemy.schema import SchemaItem

from eaief.adapters.storage.migrations.retrieval_schema import FTS_TABLES
from eaief.adapters.storage.schema import metadata

connection = context.config.attributes["connection"]


def include_object(
    obj: SchemaItem, name: str | None, kind: str, reflected: bool, compare_to: SchemaItem | None
) -> bool:
    """FTS5 owns its shadows and supplies the SQLite equivalent of the PostgreSQL postings."""
    return not (
        connection.dialect.name == "sqlite"
        and (kind == "table" and (name in FTS_TABLES or name == "index_postings"))
    )


context.configure(connection=connection, target_metadata=metadata, include_object=include_object)
with context.begin_transaction():
    context.run_migrations()
