"""Add governed action indexes and preserve the provisioned application rights."""

from alembic import op
from sqlalchemy import MetaData

from eaief.adapters.storage.migrations.action_schema import action_tables
from eaief.kernel.errors import StorageError

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    tables = action_tables(MetaData())
    for table in tables.values():
        table.create(connection)
    if connection.dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER immutable_action_links_{action} BEFORE {action} ON action_links "
                "BEGIN SELECT RAISE(ABORT, 'immutable action link'); END"
            )
        op.execute(
            "CREATE TRIGGER immutable_action_links_replace BEFORE INSERT ON action_links "
            "WHEN EXISTS (SELECT 1 FROM action_links WHERE tenant=NEW.tenant AND "
            "relation=NEW.relation AND owner=NEW.owner AND sequence=NEW.sequence) "
            "BEGIN SELECT RAISE(ABORT, 'immutable action link'); END"
        )
        return
    predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
    for name, source, privileges in (
        ("action_links", "delivery_decisions", ("SELECT", "INSERT")),
        ("action_recovery", "leases", ("SELECT", "INSERT", "UPDATE")),
    ):
        op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_scope ON {name} USING ({predicate}) WITH CHECK ({predicate})"
        )
        grants = connection.exec_driver_sql(
            "SELECT grantee, privilege_type, is_grantable FROM information_schema.table_privileges "
            f"WHERE table_schema=current_schema() AND table_name='{source}' AND grantee<>current_user"
        )
        for grantee, privilege, grantable in grants:
            if privilege in privileges:
                role = (
                    "PUBLIC"
                    if grantee == "PUBLIC"
                    else connection.dialect.identifier_preparer.quote_identifier(grantee)
                )
                option = " WITH GRANT OPTION" if grantable == "YES" else ""
                connection.exec_driver_sql(f"GRANT {privilege} ON {name} TO {role}{option}")


def downgrade() -> None:
    raise StorageError("Governed actions support forward migrations only.")
