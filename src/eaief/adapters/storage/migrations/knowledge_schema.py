"""Tenant-first knowledge and preservation projections at revision 0013."""

import sqlalchemy as sa


def knowledge_tables(metadata: sa.MetaData) -> dict[str, sa.Table]:
    tables: dict[str, sa.Table] = {}
    types = {
        "integer": sa.Integer,
        "number": sa.BigInteger,
        "flag": sa.Boolean,
        "bytes": sa.LargeBinary,
        "text": sa.Text,
    }

    def table(name: str, key: str, fields: str, *indexes: str) -> None:
        columns: list[sa.Column[object]] = []
        for part in ("tenant " + key + " " + fields).split():
            field, _, kind = part.partition(":")
            columns.append(
                sa.Column(
                    field,
                    types[kind.rstrip("?") or "text"],
                    primary_key=part in ("tenant " + key).split(),
                    nullable=kind.endswith("?"),
                )
            )
        t = sa.Table(name, metadata, *columns)
        tables[name] = t
        for names in indexes:
            label, *keys = names.split()
            sa.Index("ix_knowledge_" + label, t.c.tenant, *(t.c[k] for k in keys))

    target = "kind identifier revision:integer"
    table(
        "knowledge_active", "scope_key series_key", "scope series item:text? item_revision:integer?"
    )
    table(
        "knowledge_dependencies",
        "parent_kind parent_id parent_revision:integer child_kind child_id child_revision:integer",
        "",
        "parents child_kind child_id child_revision parent_kind parent_id parent_revision",
    )
    table(
        "knowledge_hold_coverage",
        "kind identifier live:flag hold_id",
        "hold_revision:integer expiry:number?",
        "expiry live expiry hold_id kind identifier",
        "coverage hold_id kind identifier",
    )
    table(
        "knowledge_notices",
        "sequence:number",
        "notice revision:integer done:flag",
        "pending done sequence",
        "notice notice",
    )
    table(
        "knowledge_effects",
        "sequence:number " + target,
        "operation pending:flag",
        "target kind identifier revision pending sequence",
        "batch sequence pending kind identifier revision",
    )
    table(
        "knowledge_reviews",
        "item content_digest destination reviewer proof",
        "item_revision:integer",
    )
    table(
        "knowledge_flags",
        target + " sequence:number",
        "flag_id opened:flag",
        "flags opened flag_id",
    )
    table(
        "knowledge_learning", "run delivery batch", "done:flag", "learning done run delivery batch"
    )
    table("knowledge_feedback", target + " feedback", "")
    table("knowledge_copies", "owner address", "generation cursor:number ready:flag")
    table("knowledge_stops", target, "sequence:number")
    table(
        "knowledge_preserved_segments",
        "source_object package revision:integer position:integer",
        "source body:bytes?",
        "preserved source source_object",
    )
    return tables
