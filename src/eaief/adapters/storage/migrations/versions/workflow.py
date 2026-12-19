"""Add workflow indexes under the same tenant and application grants as their source records."""

from alembic import op
from sqlalchemy import MetaData

from eaief.adapters.storage.migrations.workflow_schema import workflow_tables
from eaief.kernel.errors import StorageError

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    for table in workflow_tables(MetaData()).values():
        table.create(connection)
    if connection.dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER immutable_workflow_steps_{action} BEFORE {action} ON workflow_steps "
                "BEGIN SELECT RAISE(ABORT, 'immutable checkpoint'); END"
            )
        op.execute(
            "CREATE TRIGGER immutable_workflow_steps_replace BEFORE INSERT ON workflow_steps "
            "WHEN EXISTS (SELECT 1 FROM workflow_steps WHERE tenant=NEW.tenant AND "
            "(checkpoint=NEW.checkpoint OR (run=NEW.run AND (sequence=NEW.sequence OR "
            "(stage=NEW.stage AND iteration=NEW.iteration AND attempt=NEW.attempt))))) "
            "BEGIN SELECT RAISE(ABORT, 'immutable checkpoint'); END"
        )
        return
    predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
    for name, source, privileges in (
        ("workflow_steps", "action_links", ("SELECT", "INSERT")),
        ("workflow_work", "action_recovery", ("SELECT", "INSERT", "UPDATE")),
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
    raise StorageError("Workflow storage supports forward migrations only.")
