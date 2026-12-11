"""Append-only indexes shared by ordinary and blank verification decisions."""

import sqlalchemy as sa


def delivery_tables(metadata: sa.MetaData) -> dict[str, sa.Table]:
    decisions = sa.Table(
        "delivery_decisions",
        metadata,
        sa.Column("tenant", sa.Text, primary_key=True),
        sa.Column("identifier", sa.Text, primary_key=True),
        sa.Column("revision", sa.Integer, primary_key=True),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("wire_digest", sa.Text, nullable=False),
        sa.Column("wire", sa.LargeBinary, nullable=False),
        sa.Column("task_id", sa.Text, nullable=False),
        sa.Column("task_revision", sa.Integer, nullable=False),
        sa.Column("sequence", sa.Integer, nullable=False),
        sa.Column("request_id", sa.Text, nullable=False),
        sa.Column("observation_id", sa.Text, nullable=False),
        sa.Column("observation_revision", sa.Integer, nullable=False),
        sa.UniqueConstraint("tenant", "task_id", "task_revision", "sequence"),
        sa.UniqueConstraint("tenant", "request_id"),
        sa.CheckConstraint("sequence > 0 AND revision > 0"),
    )
    sa.Index(
        "ix_delivery_observation",
        decisions.c.tenant,
        decisions.c.observation_id,
        decisions.c.observation_revision,
        decisions.c.identifier,
        decisions.c.revision,
    )
    dependencies = sa.Table(
        "delivery_dependencies",
        metadata,
        sa.Column("tenant", sa.Text, primary_key=True),
        sa.Column("role", sa.Text, primary_key=True),
        sa.Column("parent_id", sa.Text, primary_key=True),
        sa.Column("parent_revision", sa.Integer, primary_key=True),
        sa.Column("identifier", sa.Text, primary_key=True),
        sa.Column("revision", sa.Integer, primary_key=True),
        sa.Column("claim_id", sa.Text, primary_key=True),
    )
    sa.Index(
        "ix_delivery_dependencies_by_decision",
        dependencies.c.tenant,
        dependencies.c.identifier,
        dependencies.c.revision,
        dependencies.c.role,
        dependencies.c.claim_id,
        dependencies.c.parent_id,
        dependencies.c.parent_revision,
    )
    claims = sa.Table(
        "delivery_claims",
        metadata,
        sa.Column("tenant", sa.Text, primary_key=True),
        sa.Column("identifier", sa.Text, primary_key=True),
        sa.Column("revision", sa.Integer, primary_key=True),
        sa.Column("claim_id", sa.Text, primary_key=True),
        sa.Column("claim_revision", sa.Integer, nullable=False),
        sa.Column("assessment_id", sa.Text, nullable=False),
        sa.Column("assessment_revision", sa.Integer, nullable=False),
        sa.Column("outcome", sa.Text, nullable=False),
        sa.Column("material", sa.Boolean, nullable=False),
        sa.Column("present", sa.Boolean, nullable=False),
    )
    return {table.name: table for table in (decisions, dependencies, claims)}
