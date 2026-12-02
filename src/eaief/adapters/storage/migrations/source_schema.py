"""Frozen WP-05 tenant indexes. Aggregate revisions and audit bytes use the existing repositories."""

from sqlalchemy import Column, LargeBinary, MetaData, String, Table


def source_tables(metadata: MetaData) -> dict[str, Table]:
    """Build the tenant/owner/key indexes used alongside immutable v3 revisions."""
    return {
        name: Table(
            name,
            metadata,
            Column("tenant", String, primary_key=True),
            Column("owner", String, primary_key=True),
            Column("key", String, primary_key=True),
            Column("document", LargeBinary, nullable=False),
        )
        for name in (
            "source_settings",
            "source_views",
            "ingestion_runs",
            "ingestion_cursors",
            "object_heads",
            "source_quarantine",
            "type_versions",
            "type_migrations",
        )
    }
