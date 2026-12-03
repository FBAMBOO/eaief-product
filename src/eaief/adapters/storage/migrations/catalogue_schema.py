"""WP-06 tenant registers, immutable-evidence lookup keys and per-object consumer positions."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Index,
    LargeBinary,
    MetaData,
    String,
    Table,
)


def catalogue_tables(metadata: MetaData) -> dict[str, Table]:
    """Build the catalogue indexes for migration and SQLAlchemy schema comparison."""
    bindings = Table(
        "catalogue_bindings",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("binding", String, primary_key=True),
        Column("document", LargeBinary, nullable=False),
    )
    positions = Table(
        "catalogue_positions",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("binding", String, primary_key=True),
        Column("subject", String, primary_key=True),
        Column("sequence", BigInteger, nullable=False),
        Column("withheld", Boolean, nullable=False),
        CheckConstraint("sequence > 0"),
    )
    evidence = Table(
        "catalogue_evidence",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("identifier", String, primary_key=True),
        Column("binding", String, nullable=False),
        Column("object_id", String, nullable=False),
        Column("claim", String, nullable=False),
        Column("predicate", String, nullable=False),
        Column("valid_from", BigInteger, nullable=False),
        Column("valid_until", BigInteger),
        Column("recorded_at", BigInteger, nullable=False),
        Column("superseded_at", BigInteger),
        CheckConstraint("valid_until IS NULL OR valid_from < valid_until"),
        CheckConstraint("superseded_at IS NULL OR recorded_at < superseded_at"),
    )
    Index("ix_catalogue_claim", evidence.c.tenant, evidence.c.claim, evidence.c.recorded_at)
    Index(
        "ix_catalogue_object",
        evidence.c.tenant,
        evidence.c.binding,
        evidence.c.object_id,
        evidence.c.superseded_at,
    )
    Index("ix_catalogue_predicate", evidence.c.tenant, evidence.c.predicate, evidence.c.recorded_at)
    clock = Table(
        "catalogue_clock",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("recorded_at", BigInteger, nullable=False),
        Column("audit_sequence", BigInteger, nullable=False),
        CheckConstraint("audit_sequence >= 0"),
    )
    records = Table(
        "catalogue_records",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("kind", String, primary_key=True),
        Column("key", String, primary_key=True),
        Column("identifier", String, primary_key=True),
        Column("recorded_at", BigInteger, nullable=False),
        Column("document", LargeBinary, nullable=False),
    )
    Index("ix_catalogue_records_time", records.c.tenant, records.c.kind, records.c.recorded_at)
    return {t.name: t for t in (bindings, positions, evidence, clock, records)}
