"""Backfill exact support and live hold lookups without changing an old wire."""

import json
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from alembic import op

from eaief.adapters.storage.migrations.context_schema import context_tables
from eaief.adapters.storage.migrations.initial_schema import initial_metadata
from eaief.adapters.storage.migrations.knowledge_schema import knowledge_tables
from eaief.kernel.errors import StorageError

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

_KINDS = {
    "InformationObject": "information",
    "Evidence": "evidence",
    "KnowledgeItem": "knowledge",
    "ModelObservation": "model_observation",
    "ContextPackage": "context",
    "Task": "task",
    "SufficiencyReport": "gate",
    "Execution": "execution",
    "Validation": "validation",
    "Claim": "other_registered",
    "ModelInputRecord": "other_registered",
    "Delivery": "other_registered",
    "BlankOutputDelivery": "other_registered",
    "ClaimAssessment": "other_registered",
    "WorkflowRun": "other_registered",
    "StageCheckpoint": "other_registered",
    "ActionIntent": "other_registered",
}


def _parents(value: object, tenant: str) -> set[tuple[str, str, int]]:
    if isinstance(value, dict):
        if set(value) == {"tenant", "kind", "id", "revision"}:
            if value["tenant"] == tenant:
                return {(value["kind"], value["id"], value["revision"])}
            return set()
        return _parents(list(value.values()), tenant)
    refs: set[tuple[str, str, int]] = set()
    if isinstance(value, list):
        for item in value:
            refs.update(_parents(item, tenant))
    return refs


def upgrade() -> None:
    db = op.get_bind()
    metadata = initial_metadata()
    revisions = metadata.tables["revisions"]
    packages = context_tables(metadata)["context_packages"]
    tables = knowledge_tables(metadata)
    for table in tables.values():
        table.create(db)
    postgres = db.dialect.name == "postgresql"
    if postgres:
        for table in (revisions, packages):
            db.exec_driver_sql(f"LOCK TABLE {table.name} IN SHARE ROW EXCLUSIVE MODE")
            db.exec_driver_sql(
                f"CREATE POLICY knowledge_0013_copy ON {table.name} FOR SELECT TO CURRENT_USER USING (true)"
            )
    edges = tables["knowledge_dependencies"]
    for table, wire, model in (
        (revisions, revisions.c.wire, revisions.c.model),
        (packages, packages.c.manifest, sa.literal("ContextPackage")),
    ):
        query = sa.select(table.c.tenant, table.c.identifier, table.c.revision, model, wire).where(
            model.in_(_KINDS)
        )
        with db.execute(query.execution_options(yield_per=128)) as rows:
            for group in rows.partitions(128):
                batch = []
                for tenant, identifier, number, name, raw in group:
                    for kind, parent, version in _parents(json.loads(raw), tenant):
                        batch.append(
                            dict(
                                tenant=tenant,
                                parent_kind=kind,
                                parent_id=parent,
                                parent_revision=version,
                                child_kind=_KINDS[name],
                                child_id=identifier,
                                child_revision=number,
                            )
                        )
                if batch:
                    db.execute(sa.insert(edges), batch)
    holds = (
        sa.select(
            revisions.c.tenant, revisions.c.identifier, revisions.c.revision, revisions.c.wire
        )
        .where(revisions.c.model == "Hold")
        .order_by(revisions.c.tenant, revisions.c.identifier, revisions.c.revision.desc())
    )
    previous = None
    for tenant, identifier, number, raw in db.execute(holds):
        if previous == (tenant, identifier):
            continue
        previous = (tenant, identifier)
        hold = json.loads(raw)
        target = hold["target"]
        if target["tenant"] != tenant:
            continue
        expiry = hold["expires_at"]
        if expiry:
            expiry = (
                datetime.fromisoformat(expiry.replace("Z", "+00:00"))
                - datetime(1970, 1, 1, tzinfo=UTC)
            ) // timedelta(microseconds=1)
        pending = [(target["kind"], target["id"], target["revision"])]
        seen = set()
        indexed = set()
        while pending:
            kind, key, version = pending.pop()
            if (kind, key, version) in seen:
                continue
            seen.add((kind, key, version))
            if (kind, key) not in indexed:
                db.execute(
                    sa.insert(tables["knowledge_hold_coverage"]).values(
                        tenant=tenant,
                        kind=kind,
                        identifier=key,
                        live=True,
                        hold_id=identifier,
                        hold_revision=number,
                        expiry=expiry,
                    )
                )
                indexed.add((kind, key))
            if kind != "information":
                pending.extend(
                    tuple(row)
                    for row in db.execute(
                        sa.select(
                            edges.c.parent_kind, edges.c.parent_id, edges.c.parent_revision
                        ).filter_by(
                            tenant=tenant, child_kind=kind, child_id=key, child_revision=version
                        )
                    )
                )
    if not postgres:
        return
    for table in (revisions, packages):
        db.exec_driver_sql(f"DROP POLICY knowledge_0013_copy ON {table.name}")
    predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
    for name in tables:
        immutable = name in {
            "knowledge_dependencies",
            "knowledge_reviews",
            "knowledge_feedback",
            "knowledge_stops",
        }
        source = "action_links" if immutable else "action_recovery"
        op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_scope ON {name} USING ({predicate}) WITH CHECK ({predicate})"
        )
        grants = db.exec_driver_sql(
            "SELECT grantee, privilege_type, is_grantable FROM information_schema.table_privileges "
            f"WHERE table_schema=current_schema() AND table_name='{source}' AND grantee<>current_user"
        )
        for grantee, privilege, grantable in grants:
            if privilege in ("SELECT", "INSERT") or (privilege == "UPDATE" and not immutable):
                role = (
                    "PUBLIC"
                    if grantee == "PUBLIC"
                    else db.dialect.identifier_preparer.quote_identifier(grantee)
                )
                option = " WITH GRANT OPTION" if grantable == "YES" else ""
                db.exec_driver_sql(f"GRANT {privilege} ON {name} TO {role}{option}")


def downgrade() -> None:
    raise StorageError("Knowledge storage supports forward migrations only.")
