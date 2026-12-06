"""Append-only manifests and indexed, source-erasable segment text."""

from sqlalchemy import (
    Boolean,
    Column,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
)


def context_tables(metadata: MetaData) -> dict[str, Table]:
    """Declare the two tenant-local tables used to address packages and their source bytes."""
    packages = Table(
        "context_packages",
        metadata,
        Column("tenant", Text, primary_key=True),
        Column("identifier", Text, primary_key=True),
        Column("revision", Integer, primary_key=True),
        Column("lineage", Text, nullable=False),
        Column("content_digest", Text, nullable=False),
        Column("wire_digest", Text, nullable=False),
        Column("manifest", LargeBinary, nullable=False),
        UniqueConstraint("tenant", "lineage", "revision"),
        UniqueConstraint("tenant", "lineage", "content_digest"),
    )
    items = Table(
        "context_item_texts",
        metadata,
        Column("tenant", Text, primary_key=True),
        Column("identifier", Text, primary_key=True),
        Column("revision", Integer, primary_key=True),
        Column("position", Integer, primary_key=True),
        Column("source_object", Text, nullable=False),
        Column("evidence", Text, nullable=False),
        Column("body", LargeBinary),
        Column("erased", Boolean, nullable=False),
    )
    Index("ix_context_item_object", items.c.tenant, items.c.source_object)
    Index("ix_context_item_evidence", items.c.tenant, items.c.evidence)
    return {t.name: t for t in (packages, items)}
