"""Add the shared delivery lineage, request, witness and claim-presence indexes."""

from alembic import op
from sqlalchemy import MetaData, UniqueConstraint

from eaief.adapters.storage.migrations.delivery_schema import delivery_tables
from eaief.kernel.errors import StorageError

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    tables = delivery_tables(MetaData())
    postgres = connection.dialect.name == "postgresql"
    for name, table in tables.items():
        table.create(connection)
        if postgres:
            predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
            op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY tenant_scope ON {name} USING ({predicate}) WITH CHECK ({predicate})"
            )
        else:
            for action in ("UPDATE", "DELETE"):
                op.execute(
                    f"CREATE TRIGGER immutable_{name}_{action} BEFORE {action} ON {name} "
                    "BEGIN SELECT RAISE(ABORT, 'immutable delivery index'); END"
                )
            keys = [
                table.primary_key,
                *(c for c in table.constraints if isinstance(c, UniqueConstraint)),
            ]
            for index, key in enumerate(keys):
                match = " AND ".join(f"{col.name} = NEW.{col.name}" for col in key.columns)
                op.execute(
                    f"CREATE TRIGGER immutable_{name}_replace_{index} BEFORE INSERT ON {name} "
                    f"WHEN EXISTS (SELECT 1 FROM {name} WHERE {match}) "
                    "BEGIN SELECT RAISE(ABORT, 'immutable delivery index'); END"
                )
    if postgres:
        grants = connection.exec_driver_sql(
            "SELECT grantee, privilege_type FROM information_schema.table_privileges "
            "WHERE table_schema = current_schema() AND table_name = 'context_reference_links' "
            "AND privilege_type IN ('SELECT', 'INSERT') AND grantee <> current_user"
        )
        for grantee, privilege in grants:
            role = (
                "PUBLIC"
                if grantee == "PUBLIC"
                else connection.dialect.identifier_preparer.quote_identifier(grantee)
            )
            connection.exec_driver_sql(f"GRANT {privilege} ON {', '.join(tables)} TO {role}")


def downgrade() -> None:
    raise StorageError("Delivery indexes support forward migrations only.")
