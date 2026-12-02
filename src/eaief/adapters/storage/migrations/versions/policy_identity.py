"""Add immutable policy content and tenant-bound administrative state."""

from alembic import op
from sqlalchemy import MetaData

from eaief.adapters.storage.migrations.policy_schema import policy_tables
from eaief.kernel.errors import StorageError

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Install the two new tables without touching any WP-03 data."""
    bind = op.get_bind()
    for table in policy_tables(MetaData()):
        table.create(bind)
        if bind.dialect.name == "postgresql":
            op.execute(f"ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table.name} FORCE ROW LEVEL SECURITY")
            predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
            op.execute(
                f"CREATE POLICY tenant_scope ON {table.name} USING ({predicate}) WITH CHECK ({predicate})"
            )
    if bind.dialect.name == "postgresql":
        op.execute(
            "CREATE TRIGGER immutable_policy_bundles BEFORE UPDATE OR DELETE ON policy_bundles FOR EACH ROW EXECUTE FUNCTION eaief_immutable()"
        )
    else:
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER immutable_policy_bundles_{action} BEFORE {action} ON policy_bundles BEGIN SELECT RAISE(ABORT, 'immutable bundle'); END"
            )
        op.execute(
            "CREATE TRIGGER immutable_policy_bundles_replace BEFORE INSERT ON policy_bundles WHEN EXISTS (SELECT 1 FROM policy_bundles WHERE tenant = NEW.tenant AND address = NEW.address) BEGIN SELECT RAISE(ABORT, 'immutable bundle'); END"
        )


def downgrade() -> None:
    """Refuse removal of auditable policy and key history."""
    raise StorageError("The policy revision has no data-preserving downgrade.")
