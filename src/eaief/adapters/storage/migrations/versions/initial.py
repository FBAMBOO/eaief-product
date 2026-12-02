"""Create the initial store, tenant policies and append-only boundaries."""

from alembic import op

from eaief.adapters.storage.migrations.initial_schema import initial_metadata

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create tables and install the database-specific integrity controls."""
    bind = op.get_bind()
    schema = initial_metadata()
    schema.create_all(bind)
    if bind.dialect.name == "postgresql":
        from eaief.adapters.storage.postgres.initial import install_security

        install_security(bind, tuple(schema.tables))
    else:
        for table, identity in (
            ("revisions", ("tenant", "model", "identifier", "revision")),
            ("audit_entries", ("tenant", "sequence")),
        ):
            for action in ("UPDATE", "DELETE"):
                op.execute(
                    f"CREATE TRIGGER immutable_{table}_{action} BEFORE {action} ON {table} "
                    "BEGIN SELECT RAISE(ABORT, 'immutable record'); END"
                )
            # SQLite REPLACE may suppress delete triggers on connections with recursive_triggers off.
            match = " AND ".join(f"{column} = NEW.{column}" for column in identity)
            op.execute(
                f"CREATE TRIGGER immutable_{table}_replace BEFORE INSERT ON {table} "
                f"WHEN EXISTS (SELECT 1 FROM {table} WHERE {match}) "
                "BEGIN SELECT RAISE(ABORT, 'immutable record'); END"
            )


def downgrade() -> None:
    """Refuse a destructive downgrade of the initial release."""
    from eaief.kernel.errors import StorageError

    raise StorageError("The initial storage revision has no data-preserving downgrade.")
