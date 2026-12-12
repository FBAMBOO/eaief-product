"""Tenant-leading immutable action indexes and the recoverable execution projection."""

import sqlalchemy as sa


def action_tables(metadata: sa.MetaData) -> dict[str, sa.Table]:
    links = sa.Table(
        "action_links",
        metadata,
        sa.Column("tenant", sa.Text, primary_key=True),
        sa.Column("relation", sa.Text, primary_key=True),
        sa.Column("owner", sa.Text, primary_key=True),
        sa.Column("sequence", sa.Integer, primary_key=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("identifier", sa.Text, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("document", sa.LargeBinary, nullable=False),
        sa.Column("digest", sa.Text, nullable=False),
        sa.CheckConstraint("sequence > 0 AND revision > 0"),
    )
    sa.Index(
        "ix_action_link_target",
        links.c.tenant,
        links.c.relation,
        links.c.kind,
        links.c.identifier,
        links.c.revision,
        links.c.owner,
        links.c.sequence,
    )
    recovery = sa.Table(
        "action_recovery",
        metadata,
        sa.Column("tenant", sa.Text, primary_key=True),
        sa.Column("execution", sa.Text, primary_key=True),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("lease_expires", sa.BigInteger, nullable=False),
        sa.Column("compensation_claim", sa.Text),
        sa.UniqueConstraint("tenant", "compensation_claim"),
    )
    sa.Index(
        "ix_action_recovery_due",
        recovery.c.tenant,
        recovery.c.state,
        recovery.c.lease_expires,
        recovery.c.execution,
    )
    return {table.name: table for table in (links, recovery)}
