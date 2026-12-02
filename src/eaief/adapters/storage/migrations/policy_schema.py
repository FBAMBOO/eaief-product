"""Additional tables owned by the WP-04 migration."""

from sqlalchemy import Column, LargeBinary, MetaData, String, Table


def policy_tables(metadata: MetaData) -> tuple[Table, Table]:
    """Attach tenant-keyed policy content and identity state to the given metadata."""
    bundles = Table(
        "policy_bundles",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("address", String, primary_key=True),
        Column("document", LargeBinary, nullable=False),
    )
    state = Table(
        "security_state",
        metadata,
        Column("tenant", String, primary_key=True),
        Column("namespace", String, primary_key=True),
        Column("key", String, primary_key=True),
        Column("document", LargeBinary, nullable=False),
    )
    return bundles, state
