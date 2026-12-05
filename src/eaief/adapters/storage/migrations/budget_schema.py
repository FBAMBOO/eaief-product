"""Physical indexes and current balances for the atomic budget writer."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
)


def budget_tables(metadata: MetaData) -> dict[str, Table]:
    """Build the tenant-local scope and expiry indexes."""
    accounts = Table(
        "budget_accounts",
        metadata,
        Column("tenant", Text, primary_key=True),
        Column("identifier", Text, primary_key=True),
        Column("task", Text, nullable=False),
        Column("stage", Text, nullable=False),
        Column("dimension", Text, nullable=False),
        Column("held", Text, nullable=False),
        Column("spent", Text, nullable=False),
        Column("overrun", Boolean, nullable=False),
        Column("version", Integer, nullable=False),
        UniqueConstraint("tenant", "task", "stage", "dimension"),
    )
    reservations = Table(
        "budget_reservations",
        metadata,
        Column("tenant", Text, primary_key=True),
        Column("identifier", Text, primary_key=True),
        Column("task", Text, nullable=False),
        Column("stage", Text, nullable=False),
        Column("dimension", Text, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("state", Text, nullable=False),
        Column("expires_at", BigInteger, nullable=False),
    )
    Index(
        "ix_budget_expiry", reservations.c.tenant, reservations.c.state, reservations.c.expires_at
    )
    return {t.name: t for t in (accounts, reservations)}
