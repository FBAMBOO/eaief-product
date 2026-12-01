"""A loopback PostgreSQL authority port bound to one authenticated tenant login."""
from contextlib import contextmanager
import re
from threading import Lock

import psycopg
from psycopg.types.json import Jsonb


class LocalTenantStore:
    """Construct from trusted local credentials once, then give this port to that principal.

    One physical connection is reused by a single identity. Each read or commit is a
    separate transaction. Call close() or use a with block to release the connection.
    """

    def __init__(self, *, port, database, login, password):
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ValueError("An explicit local PostgreSQL port is required")
        if any(not isinstance(s, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", s)
               for s in (database, login)) or not password:
            raise ValueError("Trusted database, tenant login and credential are required")
        self._login = login
        self._lock = Lock()
        self._db = psycopg.connect(host="127.0.0.1", hostaddr="127.0.0.1", port=port,
                                   dbname=database, user=login, password=password,
                                   autocommit=True, connect_timeout=4)
        try:
            with self._session():
                pass
        except BaseException:
            self.close()
            raise

    @contextmanager
    def _session(self):
        with self._lock:
            with self._db.transaction():
                verified = self._db.execute("""
                    SELECT session_user = %s AND current_user = %s
                      AND inet_server_addr() = '127.0.0.1'::inet
                      AND current_setting('server_version_num') = '160016'
                      AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
                      AND NOT rolcreatedb AND NOT rolreplication
                      AND pg_has_role(session_user, 'eaief_store_client', 'MEMBER')
                      AND NOT EXISTS (
                          SELECT 1 FROM pg_catalog.pg_roles privileged
                          WHERE (privileged.rolsuper OR privileged.rolbypassrls OR privileged.rolcreaterole)
                            AND pg_has_role(session_user, privileged.oid, 'MEMBER')
                      )
                      AND NOT has_table_privilege(session_user, 'eaief_store.tenant_source', 'INSERT,UPDATE,DELETE,TRUNCATE')
                      AND NOT has_table_privilege(session_user, 'eaief_store.item_revision', 'UPDATE,DELETE,TRUNCATE')
                      AND (SELECT count(*) = 2 FROM pg_catalog.pg_class
                           WHERE oid IN ('eaief_store.tenant_source'::regclass, 'eaief_store.item_revision'::regclass)
                             AND relrowsecurity AND relforcerowsecurity
                             AND NOT pg_has_role(session_user, relowner, 'MEMBER'))
                    FROM pg_catalog.pg_roles WHERE rolname = session_user
                """, (self._login, self._login)).fetchone()
                if verified != (True,):
                    raise PermissionError("Session does not satisfy the local tenant profile")
                yield self._db

    def read(self, item_id, revision):
        """Return the authorized revision as (source_key, payload), or None."""
        with self._session() as db:
            return db.execute("""
                SELECT source_key, payload FROM eaief_store.item_revision
                WHERE tenant = session_user AND item_id = %s AND revision = %s
            """, (item_id, revision)).fetchone()

    def commit(self, item_id, revision, source_key, payload):
        """Append one immutable revision. Identical retries reuse the existing row."""
        with self._session() as db:
            inserted = db.execute("""
                INSERT INTO eaief_store.item_revision (item_id, revision, source_key, payload)
                VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING revision
            """, (item_id, revision, source_key, Jsonb(payload))).fetchone()
            if inserted is None:
                matching = db.execute("""
                    SELECT 1 FROM eaief_store.item_revision
                    WHERE tenant = session_user AND item_id = %s AND revision = %s
                      AND source_key = %s AND payload = %s
                """, (item_id, revision, source_key, Jsonb(payload))).fetchone()
                if matching is None:
                    raise ValueError("An existing revision has different content")
            return revision

    def close(self):
        with self._lock:
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
