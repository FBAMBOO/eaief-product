"""Tenant-bound search segments and the transactional revision-consumer position."""

from sqlalchemy import (
    Column,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TSVECTOR

# FTS5 owns these external-content index internals. Alembic reflects only ordinary tables.
FTS_TABLES = frozenset(
    {
        "segment_fts",
        "segment_fts_data",
        "segment_fts_idx",
        "segment_fts_docsize",
        "segment_fts_config",
    }
)


def retrieval_tables(metadata: MetaData) -> dict[str, Table]:
    """Define stable segment rowids for FTS5 and the native PostgreSQL inverted index."""
    segments = Table(
        "index_segments",
        metadata,
        Column("segment_id", Integer, Identity(), primary_key=True),
        Column("tenant", String, nullable=False),
        Column("generation", String, nullable=False, server_default="initial"),
        Column("object_id", String, nullable=False),
        Column("revision", Integer, nullable=False),
        Column("locator_key", String, nullable=False),
        Column("locator", Text, nullable=False),
        Column("source_id", String, nullable=False),
        Column("head_key", String, nullable=False),
        Column("body", Text, nullable=False),
        Column("lexemes", Text().with_variant(TSVECTOR(), "postgresql"), nullable=False),
        Column("embedding", LargeBinary),
        Column("embedder", String),
        Column("dimension", Integer),
        UniqueConstraint("tenant", "generation", "object_id", "revision", "locator_key"),
    )
    postings = Table(
        "index_postings",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("lexeme", String, primary_key=True),
        Column("segment_id", Integer, primary_key=True),
    )
    Index("ix_index_postings_segment", postings.c.tenant, postings.c.segment_id)
    positions = Table(
        "index_positions",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("sequence", Integer, nullable=False, server_default="0"),
        Column("generation", String, nullable=False, server_default="initial"),
        Column("version", Integer, nullable=False, server_default="0"),
    )
    return {t.name: t for t in (segments, positions, postings)}
