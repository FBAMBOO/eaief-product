"""Run migrations on the connection and transaction supplied by the operator."""

from alembic import context

from eaief.adapters.storage.schema import metadata

context.configure(connection=context.config.attributes["connection"], target_metadata=metadata)
with context.begin_transaction():
    context.run_migrations()
