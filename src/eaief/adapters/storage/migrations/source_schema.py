"""Frozen WP-05 tenant indexes. Aggregate revisions and audit bytes use the existing repositories."""

from sqlalchemy import Column, LargeBinary, MetaData, String, Table


def source_tables(metadata: MetaData) -> dict[str, Table]:
    """Build the tenant/owner/key indexes used alongside immutable v3 revisions."""
    tables = {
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
            "source_pages",
            "source_blobs",
            "ingestion_runs",
            "ingestion_cursors",
            "object_heads",
            "source_quarantine",
            "type_versions",
            "type_migrations",
        )
    }

    # A portable locator can exceed PostgreSQL's B-tree item limit. Preserve it for
    # exact comparison and paging, and index a fixed-size address for point reads.
    tables["source_entries"] = Table(
        "source_entries",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("owner", String, primary_key=True),
        Column("key_digest", String, primary_key=True),
        Column("key", String, nullable=False),
        Column("document", LargeBinary, nullable=False),
    )
    return tables
