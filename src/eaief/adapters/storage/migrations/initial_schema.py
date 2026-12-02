"""Frozen table definitions for the first storage revision."""

import sqlalchemy as sa


def initial_metadata() -> sa.MetaData:
    """Build an independent snapshot so later metadata changes cannot alter this migration."""
    metadata = sa.MetaData()

    def key(name: str) -> sa.Column[str]:
        return sa.Column(name, sa.Text, primary_key=True)

    def number(name: str, primary: bool = False) -> sa.Column[int]:
        return sa.Column(name, sa.Integer, primary_key=primary, nullable=False)

    def label(name: str) -> sa.Column[str]:
        return sa.Column(name, sa.Text, nullable=False)

    def wire() -> sa.Column[bytes]:
        return sa.Column("wire", sa.LargeBinary, nullable=False)

    sa.Table(
        "revisions",
        metadata,
        key("tenant"),
        key("model"),
        key("identifier"),
        number("revision", True),
        label("digest"),
        label("wire_digest"),
        sa.Column("state", sa.Text),
        wire(),
        sa.CheckConstraint("revision > 0"),
    )
    sa.Table(
        "request_bindings",
        metadata,
        key("tenant"),
        key("operation"),
        key("key"),
        label("fingerprint"),
        label("wire_digest"),
        wire(),
    )
    sa.Table(
        "leases",
        metadata,
        key("tenant"),
        key("namespace"),
        key("kind"),
        key("identifier"),
        number("revision", True),
        number("fence"),
        sa.Column("holder", sa.Text),
        label("expires_at"),
    )
    sa.Table(
        "outbox",
        metadata,
        key("tenant"),
        key("subject"),
        number("sequence", True),
        label("event_id"),
        label("digest"),
        label("wire_digest"),
        wire(),
        sa.Column("delivered", sa.Boolean, nullable=False),
        sa.UniqueConstraint("tenant", "event_id"),
        sa.CheckConstraint("sequence > 0"),
    )
    sa.Table(
        "audit_entries",
        metadata,
        key("tenant"),
        number("sequence", True),
        label("chain_digest"),
        wire(),
        sa.CheckConstraint("sequence > 0"),
    )
    sa.Table("audit_heads", metadata, key("tenant"), number("sequence"), label("chain_digest"))
    # Private database infrastructure. SQLite binds the tenant directly on the unit of work.
    sa.Table("transaction_scope", metadata, key("transaction_id"), label("tenant"))
    return metadata
