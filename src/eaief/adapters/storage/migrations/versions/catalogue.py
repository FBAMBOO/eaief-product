"""Add tenant-bound catalogue binding, temporal lookup and replay indexes."""

from alembic import op
from sqlalchemy import MetaData

from eaief.adapters.storage.migrations.catalogue_schema import catalogue_tables
from eaief.kernel.errors import StorageError

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create catalogue storage and force the tenant policy on reads as well as writes."""
    connection = op.get_bind()
    for name, table in catalogue_tables(MetaData()).items():
        table.create(connection)
        if connection.dialect.name == "postgresql":
            predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
            op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY tenant_scope ON {name} USING ({predicate}) WITH CHECK ({predicate})"
            )


def downgrade() -> None:
    """Refuse to discard evidence lineage and projection positions."""
    raise StorageError("The catalogue revision has no data-preserving downgrade.")
