"""Control the retained audit marker payload while preserving its signed delivery history."""
from datetime import datetime
from pathlib import Path

from . import AuditPort


def migrate(connection):
    """Install the marker-retention migration on an authorized PG audit database."""
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(current_database() || '.eaief_audit.marker_retention',0))")
        if connection.execute("SELECT to_regprocedure('eaief_audit.dispose_marker(name,text,text,text)') IS NOT NULL").fetchone()[0]:
            return False
        schema = Path(__file__).with_name("001_transactional_events.sql").read_text(encoding="utf-8")
        _, migration = schema.split("-- BEGIN MARKER RETENTION MIGRATION\n")
        migration, _ = migration.split("-- END MARKER RETENTION MIGRATION\n")
        connection.execute(migration)
        return True


class AuditRetention:
    """Use a source login to inspect and a separately scoped retention login to dispose."""
    def __init__(self, port: AuditPort):
        self._port = port

    def read(self, event_id):
        """Read only a current, policy-bound payload of the active source tenant."""
        with self._port._connection("eaief_store_client") as conn:
            row = conn.execute("SELECT * FROM eaief_audit.read_marker(%s)", (event_id,)).fetchone()
        if row is None:
            return {"state": "unknown"}
        digest, payload, expires_at, deleted_at, readable = row
        if readable:
            state = "retained"
        elif deleted_at is not None:
            state = "deleted"
        else:
            state = "restricted"
        return {"state": state, "digest": digest, "payload": payload, "expires_at": expires_at, "deleted_at": deleted_at}

    def bind_legacy(self, tenant, source, event_id, digest, created_at):
        """Bind an existing marker using its independently recorded creation time and the applicable policy."""
        if not isinstance(created_at, datetime) or created_at.utcoffset() is None:
            raise ValueError("An aware event creation timestamp is required")
        with self._port._connection("eaief_audit_retention") as conn:
            return conn.execute("SELECT eaief_audit.bind_marker_deadline(%s,%s,%s,%s,%s)",
                                (tenant, source, event_id, digest, created_at)).fetchone()[0]

    def dispose(self, tenant, source, event_id, digest):
        """Purge only an expired and acknowledged marker body in the operator's source scope."""
        with self._port._connection("eaief_audit_retention") as conn:
            row = conn.execute("SELECT * FROM eaief_audit.dispose_marker(%s,%s,%s,%s)",
                               (tenant, source, event_id, digest)).fetchone()
        if row is None:
            return {"state": "unknown"}
        state, actual, expires_at, deleted_at = row
        return {"state": state, "digest": actual, "expires_at": expires_at, "deleted_at": deleted_at}

