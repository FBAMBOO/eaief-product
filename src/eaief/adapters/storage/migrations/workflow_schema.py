"""Tenant-bound scheduler projection and immutable checkpoint positions for revision 0012."""

import sqlalchemy as sa


def workflow_tables(metadata: sa.MetaData) -> dict[str, sa.Table]:
    work = sa.Table(
        "workflow_work",
        metadata,
        sa.Column("tenant", sa.Text, primary_key=True),
        sa.Column("run", sa.Text, primary_key=True),
        sa.Column("task", sa.Text, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("due", sa.BigInteger),
        sa.UniqueConstraint("tenant", "task"),
        sa.CheckConstraint("revision > 0"),
    )
    sa.Index("ix_workflow_due", work.c.tenant, work.c.due, work.c.run)
    steps = sa.Table(
        "workflow_steps",
        metadata,
        sa.Column("tenant", sa.Text, primary_key=True),
        sa.Column("run", sa.Text, primary_key=True),
        sa.Column("sequence", sa.Integer, primary_key=True),
        sa.Column("stage", sa.Text, nullable=False),
        sa.Column("iteration", sa.Integer, nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("checkpoint", sa.Text, nullable=False),
        sa.UniqueConstraint("tenant", "run", "stage", "iteration", "attempt"),
        sa.UniqueConstraint("tenant", "checkpoint"),
        sa.CheckConstraint("sequence > 0 AND iteration >= 0 AND attempt > 0"),
    )
    return {table.name: table for table in (work, steps)}
