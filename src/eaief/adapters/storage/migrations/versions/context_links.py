"""Index existing and future context references without modifying immutable records."""

import json

from alembic import op
from sqlalchemy import insert, select, tuple_

from eaief.adapters.storage.migrations.context_links import context_links
from eaief.adapters.storage.migrations.context_schema import context_tables
from eaief.adapters.storage.migrations.initial_schema import initial_metadata
from eaief.kernel.errors import StorageError

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    metadata = initial_metadata()
    packages = context_tables(metadata)["context_packages"]
    revisions = metadata.tables["revisions"]
    links = context_links(metadata)
    links.create(connection)
    postgres = connection.dialect.name == "postgresql"
    if postgres:
        # The migration owner can read the old rows only inside this DDL transaction.
        # Concurrent writers resume after the index and its normal tenant policy are installed.
        for table in (packages, revisions):
            connection.exec_driver_sql(f"LOCK TABLE {table.name} IN SHARE ROW EXCLUSIVE MODE")
            connection.exec_driver_sql(
                f"CREATE POLICY context_0009_copy ON {table.name} FOR SELECT TO CURRENT_USER "
                "USING (true)"
            )

    for table, wire, model, field, relation in (
        (packages, packages.c.manifest, None, "task", "task-package"),
        (revisions, revisions.c.wire, "ModelInputRecord", "context", "package-input"),
        (revisions, revisions.c.wire, "ModelObservation", "input_record", "input-observation"),
    ):
        query = select(table.c.tenant, table.c.identifier, table.c.revision, wire)
        if model is not None:
            query = query.where(table.c.model == model)
        with connection.execute(query.execution_options(yield_per=128)) as rows:
            for group in rows.partitions(128):
                batch = []
                for tenant, identifier, number, raw in group:
                    parent = json.loads(raw).get(field)
                    if parent is None:
                        continue
                    batch.append(
                        dict(
                            tenant=tenant,
                            relation=relation,
                            parent_id=parent["id"],
                            parent_revision=parent["revision"],
                            child_id=identifier,
                            child_revision=number,
                        )
                    )
                if relation == "input-observation" and batch:
                    # Observation revisions may belong to direct calls outside a package.
                    keys = {(b["tenant"], b["parent_id"], b["parent_revision"]) for b in batch}
                    identifiers = (revisions.c.tenant, revisions.c.identifier, revisions.c.revision)
                    inputs = connection.execute(
                        select(*identifiers, revisions.c.wire).where(
                            revisions.c.model == "ModelInputRecord", tuple_(*identifiers).in_(keys)
                        )
                    )
                    backed = {
                        (t, i, r) for t, i, r, raw in inputs if json.loads(raw).get("context")
                    }
                    batch = [
                        b
                        for b in batch
                        if (b["tenant"], b["parent_id"], b["parent_revision"]) in backed
                    ]
                if batch:
                    connection.execute(insert(links), batch)

    if postgres:
        for table in (packages, revisions):
            connection.exec_driver_sql(f"DROP POLICY context_0009_copy ON {table.name}")
        predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
        op.execute("ALTER TABLE context_reference_links ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE context_reference_links FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_scope ON context_reference_links "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )
        # Existing application roles already have SELECT and INSERT on the package table.
        # Copy just those privileges onto the new append-only reference index.
        grants = connection.exec_driver_sql(
            "SELECT grantee, privilege_type FROM information_schema.table_privileges "
            "WHERE table_schema = current_schema() AND table_name = 'context_packages' "
            "AND privilege_type IN ('SELECT', 'INSERT') AND grantee <> current_user"
        )
        for grantee, privilege in grants:
            role = (
                "PUBLIC"
                if grantee == "PUBLIC"
                else connection.dialect.identifier_preparer.quote_identifier(grantee)
            )
            connection.exec_driver_sql(f"GRANT {privilege} ON context_reference_links TO {role}")


def downgrade() -> None:
    raise StorageError("Context reference indexes support forward migrations only.")
