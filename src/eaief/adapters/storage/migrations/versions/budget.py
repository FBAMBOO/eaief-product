"""Add ledger projections and force application reads and writes through tenant policies."""

from alembic import op
from sqlalchemy import MetaData

from eaief.adapters.storage.migrations.budget_schema import budget_tables
from eaief.kernel.errors import StorageError

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Install accounts and reservation heads without changing prior revisions."""
    connection = op.get_bind()
    for name, table in budget_tables(MetaData()).items():
        table.create(connection)
        if connection.dialect.name == "postgresql":
            predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
            op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY tenant_scope ON {name} USING ({predicate}) WITH CHECK ({predicate})"
            )


def downgrade() -> None:
    """Protect durable balances and outstanding reservations."""
    raise StorageError("The budget ledger supports forward migrations only.")
