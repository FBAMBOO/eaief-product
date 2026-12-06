"""Add immutable package manifests and tenant-scoped, erasable item bodies."""

from alembic import op
from sqlalchemy import MetaData

from eaief.adapters.storage.migrations.context_schema import context_tables
from eaief.kernel.errors import StorageError

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Install tenant-scoped manifests and their indexed item text."""
    connection = op.get_bind()
    for name, table in context_tables(MetaData()).items():
        table.create(connection)
        if connection.dialect.name == "postgresql":
            predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
            op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY tenant_scope ON {name} USING ({predicate}) WITH CHECK ({predicate})"
            )


def downgrade() -> None:
    """Protect stored context history."""
    raise StorageError("Context storage supports forward migrations only.")
