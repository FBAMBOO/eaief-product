"""Add native full-text projections. Authoritative access and standing remain in the store."""

from alembic import op
from sqlalchemy import MetaData

from eaief.adapters.storage.migrations.retrieval_schema import retrieval_tables
from eaief.kernel.errors import StorageError

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create search structures in the migration transaction and protect tenant rows."""
    connection = op.get_bind()
    for name, table in retrieval_tables(MetaData()).items():
        if name == "index_postings" and connection.dialect.name == "sqlite":
            continue  # The SQLite posting list is the FTS5 virtual table.
        table.create(connection)
        if connection.dialect.name == "postgresql":
            predicate = "tenant = NULLIF(current_setting('app.tenant', true), '') AND tenant = (SELECT eaief_current_tenant())"
            op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY tenant_scope ON {name} USING ({predicate}) WITH CHECK ({predicate})"
            )
    if connection.dialect.name == "postgresql":
        # @@ is not leakproof. Use indexed equality on the native vector's lexemes
        # to select candidates under RLS, and recheck @@ in the caller's query.
        op.execute("""
            CREATE FUNCTION eaief_index_terms() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP <> 'INSERT' THEN
                    DELETE FROM index_postings WHERE tenant = OLD.tenant AND segment_id = OLD.segment_id;
                END IF;
                IF TG_OP <> 'DELETE' THEN
                    INSERT INTO index_postings (tenant, lexeme, segment_id)
                    SELECT NEW.tenant, term, NEW.segment_id FROM unnest(tsvector_to_array(NEW.lexemes)) AS term;
                END IF;
                RETURN NULL;
            END $$
        """)
        op.execute("""
            CREATE TRIGGER segment_postings AFTER INSERT OR UPDATE OR DELETE ON index_segments
            FOR EACH ROW EXECUTE FUNCTION eaief_index_terms()
        """)
    else:
        op.execute(
            "CREATE VIRTUAL TABLE segment_fts USING fts5(lexemes, content='index_segments', content_rowid='segment_id')"
        )
        add = "INSERT INTO segment_fts(rowid, lexemes) VALUES (new.segment_id, new.lexemes);"
        remove = "INSERT INTO segment_fts(segment_fts, rowid, lexemes) VALUES ('delete', old.segment_id, old.lexemes);"
        for event, body in (("insert", add), ("delete", remove), ("update", remove + add)):
            op.execute(
                f"CREATE TRIGGER segment_fts_{event} AFTER {event} ON index_segments BEGIN {body} END"
            )


def downgrade() -> None:
    """Refuse a downgrade that would lose the consumer's durable position."""
    raise StorageError("The retrieval revision has no data-preserving downgrade.")
