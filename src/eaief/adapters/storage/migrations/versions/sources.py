"""Add tenant-scoped source and type indexes alongside the existing revision store."""

from alembic import op
from sqlalchemy import MetaData

from eaief.adapters.storage.migrations.source_schema import source_tables
from eaief.kernel.errors import StorageError

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the indexes and bind every PostgreSQL read and write to the current tenant."""
    bind = op.get_bind()
    for name, table in source_tables(MetaData()).items():
        table.create(bind)
        if bind.dialect.name == "postgresql":
            predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
            op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY tenant_scope ON {name} USING ({predicate}) WITH CHECK ({predicate})"
            )


def downgrade() -> None:
    """Refuse to discard source history or migration evidence."""
    raise StorageError("The source revision has no data-preserving downgrade.")
