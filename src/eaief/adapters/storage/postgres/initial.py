"""PostgreSQL security objects belonging to the immutable initial migration."""

from sqlalchemy import Connection, func, select


def install_security(connection: Connection, tables: tuple[str, ...]) -> None:
    """Bind application SQL to one tenant per transaction in the migration owner's schema."""
    # All identifiers are migration constants or the server-selected, quoted schema.
    namespace = str(connection.scalar(select(func.current_schema())))
    path = connection.dialect.identifier_preparer.quote_identifier(namespace)
    options = f"SECURITY DEFINER SET search_path = pg_catalog, {path}, pg_temp"
    setting = "NULLIF(current_setting('app.tenant', true), '')"
    for table in tables:
        connection.exec_driver_sql(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        connection.exec_driver_sql(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    connection.exec_driver_sql(
        f"CREATE POLICY tenant_scope ON transaction_scope USING (tenant = {setting}) "
        f"WITH CHECK (tenant = {setting} AND transaction_id = pg_current_xact_id()::text)"
    )
    connection.exec_driver_sql(
        f"CREATE FUNCTION eaief_bind_tenant(requested text) RETURNS void LANGUAGE plpgsql {options} AS $$ "
        "BEGIN PERFORM set_config('app.tenant', requested, true); "
        # MVCC exposes only finished transactions from previous callers, never a live peer's row.
        "DELETE FROM transaction_scope WHERE tenant = requested AND transaction_id IN ("
        "SELECT transaction_id FROM transaction_scope WHERE tenant = requested "
        "AND transaction_id <> pg_current_xact_id()::text FOR UPDATE SKIP LOCKED); "
        "INSERT INTO transaction_scope(transaction_id, tenant) VALUES (pg_current_xact_id()::text, requested); "
        "END $$"
    )
    connection.exec_driver_sql(
        f"CREATE FUNCTION eaief_current_tenant() RETURNS text LANGUAGE sql STABLE {options} AS $$ "
        f"SELECT tenant FROM transaction_scope WHERE tenant = {setting} "
        "AND transaction_id = pg_current_xact_id_if_assigned()::text $$"
    )
    connection.exec_driver_sql(
        "REVOKE EXECUTE ON FUNCTION eaief_bind_tenant(text), eaief_current_tenant() FROM PUBLIC"
    )
    for table in tables:
        if table != "transaction_scope":
            predicate = f"tenant = {setting} AND tenant = (SELECT eaief_current_tenant())"
            connection.exec_driver_sql(
                f"CREATE POLICY tenant_scope ON {table} USING ({predicate}) WITH CHECK ({predicate})"
            )
    connection.exec_driver_sql(
        "CREATE FUNCTION eaief_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ "
        "BEGIN RAISE EXCEPTION 'immutable record'; END $$"
    )
    for table in ("revisions", "audit_entries"):
        connection.exec_driver_sql(
            f"CREATE TRIGGER immutable_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION eaief_immutable()"
        )
