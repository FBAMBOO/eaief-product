"""Bind a repeatable-read snapshot for the lifetime of its own transaction."""

from alembic import op
from sqlalchemy import Connection, text

from eaief.kernel.errors import StorageError

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_BIND = "eaief_bind_tenant(text)"
_SNAPSHOT = "eaief_bind_tenant_snapshot(text)"


def _execute_grants(connection: Connection, signature: str) -> dict[str, bool]:
    rows = connection.execute(
        text("""
            SELECT pg_get_userbyid(a.grantee), bool_or(a.is_grantable)
            FROM pg_proc p
            CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a
            WHERE p.oid = CAST(:signature AS regprocedure)
              AND a.privilege_type = 'EXECUTE' AND a.grantee NOT IN (0, p.proowner)
            GROUP BY a.grantee
        """),
        {"signature": signature},
    )
    return {name: grantable for name, grantable in rows}


def upgrade() -> None:
    """Give the rollback-only binder the ordinary binder's owner and explicit execute grants."""
    con = op.get_bind()
    if con.dialect.name != "postgresql":
        return
    quote = con.dialect.identifier_preparer.quote_identifier
    schema, owner = con.execute(
        text("""
            SELECT current_schema(), pg_get_userbyid(proowner)
            FROM pg_proc WHERE oid = 'eaief_bind_tenant(text)'::regprocedure
        """)
    ).one()
    con.exec_driver_sql(
        f"""CREATE FUNCTION eaief_bind_tenant_snapshot(requested text) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, {quote(schema)}, pg_temp
        AS $$
        BEGIN
            PERFORM set_config('app.tenant', requested, true);
            INSERT INTO transaction_scope(transaction_id, tenant)
            VALUES (pg_current_xact_id()::text, requested);
        END $$
        """
    )
    con.exec_driver_sql(f"ALTER FUNCTION {_SNAPSHOT} OWNER TO {quote(owner)}")
    con.exec_driver_sql(f"REVOKE ALL ON FUNCTION {_SNAPSHOT} FROM PUBLIC")
    # Remove grants arising from current defaults before copying the existing installation's ACL.
    for role in _execute_grants(con, _SNAPSHOT):
        con.exec_driver_sql(f"REVOKE ALL ON FUNCTION {_SNAPSHOT} FROM {quote(role)}")
    for role, grantable in _execute_grants(con, _BIND).items():
        option = " WITH GRANT OPTION" if grantable else ""
        con.exec_driver_sql(f"GRANT EXECUTE ON FUNCTION {_SNAPSHOT} TO {quote(role)}{option}")


def downgrade() -> None:
    """Keep the snapshot contract until a forward migration replaces it."""
    raise StorageError("The snapshot binding revision supports forward migrations only.")
