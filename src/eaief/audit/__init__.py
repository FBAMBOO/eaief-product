"""Local transaction-bound security audit with an independently signed destination receipt."""
import hashlib
import re

from cryptography.exceptions import InvalidSignature
import psycopg
from psycopg.types.json import Jsonb
import rfc8785


class AuditPort:
    """Use separate trusted source and dispatch logins on the local PG16.16 image."""
    def __init__(self, port, database, login, password, *, receiver=None, receipt_key=None):
        if (type(port) is not int or not 1 <= port <= 65535 or not password or
                not all(isinstance(s, str) and re.fullmatch("[a-z][a-z0-9_]{0,62}", s) for s in (database,login))):
            raise ValueError("A trusted local PG login and explicit port are required")
        if (receiver is None) != (receipt_key is None):
            raise ValueError("Configure the trusted local receiver and its public key together")
        self._receiver = receiver
        self._receipt_key = receipt_key
        self._options = dict(host="127.0.0.1", hostaddr="127.0.0.1", port=port, dbname=database,
                             user=login, password=password, connect_timeout=4)

    def _connection(self, role):
        conn = psycopg.connect(**self._options)
        try:
            result = conn.execute("""
                SELECT current_user=session_user AND session_user=%s AND NOT rolsuper AND NOT rolbypassrls
                   AND NOT rolcreaterole AND NOT rolcreatedb AND inet_server_addr()='127.0.0.1'::inet
                   AND current_setting('server_version_num')='160016' AND pg_has_role(current_user,%s,'MEMBER')
                FROM pg_catalog.pg_roles WHERE rolname = current_user
            """, (self._options["user"],role)).fetchone()
            if result != (True,):
                raise PermissionError("Principal outside the local audit profile")
            return conn
        except BaseException:
            conn.close()
            raise

    def record(self, event_id, source_key, marker):
        """The DB trigger enqueues one security event in the marker transaction."""
        digest = hashlib.sha256(rfc8785.dumps({"source":source_key, "marker":marker})).hexdigest()
        with self._connection("eaief_store_client") as conn:
            row = conn.execute("""
                INSERT INTO eaief_audit.marker(event_id,source_key,body,digest)
                VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING digest
            """, (event_id,source_key,Jsonb(marker),digest)).fetchone()
            if row is None:
                row = conn.execute("SELECT digest FROM eaief_audit.marker WHERE tenant=session_user AND event_id=%s",
                                   (event_id,)).fetchone()
            if row != (digest,):
                raise ValueError("Event ID already belongs to a different marker")
            if conn.execute("SELECT eaief_audit.has_intent(%s,%s)", (event_id,digest)).fetchone() != (True,):
                raise RuntimeError("Marker has no matching durable audit intent")
        return digest

    def _confirmed(self, receipt, row):
        if row is None or row[0] != "acknowledged" or not isinstance(row[1], str):
            return "unknown"
        try:
            self._receipt_key.verify(bytes.fromhex(row[1]), rfc8785.dumps(receipt))
        except (ValueError, InvalidSignature):
            return "unknown"
        return "acknowledged"

    def _read_state(self, receipt):
        with self._connection("eaief_audit_dispatch") as conn:
            row = conn.execute("""SELECT state,receipt_signature FROM eaief_audit.outbox
                                WHERE tenant=%s AND event_id=%s AND event_digest=%s""",
                               (receipt["tenant"],receipt["event_id"],receipt["digest"])).fetchone()
            return self._confirmed(receipt, row)

    def deliver(self, event_id):
        """Sink.lookup returns a signature, None for witnessed absence, or raises OSError.

        Sink.put must deduplicate by tenant and event_id. Timed-out or unverifiable
        receipts stay unknown. The sink receives only the tenant, event ID and digest.
        """
        sink = self._receiver
        if sink is None:
            raise PermissionError("No local delivery receiver has been configured")
        with self._connection("eaief_audit_dispatch") as conn:
            row = conn.execute("SELECT tenant,event_digest,state,receipt_signature FROM eaief_audit.outbox WHERE event_id=%s FOR UPDATE",
                               (event_id,)).fetchone()
            if row is None:
                raise KeyError(event_id)
            tenant, digest, status, stored_signature = row
            receipt = {"tenant":tenant,"event_id":event_id,"digest":digest}
            if status == "acknowledged":
                return self._confirmed(receipt, (status, stored_signature))
            conn.execute("UPDATE eaief_audit.outbox SET state='unknown' WHERE event_id=%s", (event_id,))
        try:
            signature = sink.lookup(tenant,event_id)
            if signature is None:
                sink.put(receipt.copy())
                signature = sink.lookup(tenant,event_id)
            if not isinstance(signature, bytes):
                return self._read_state(receipt)
            self._receipt_key.verify(signature, rfc8785.dumps(receipt))
        except (OSError, InvalidSignature):
            return self._read_state(receipt)
        with self._connection("eaief_audit_dispatch") as conn:
            updated = conn.execute("""
                UPDATE eaief_audit.outbox SET state='acknowledged',receipt_signature=%s
                WHERE event_id=%s AND tenant=%s AND event_digest=%s AND state='unknown' RETURNING state,receipt_signature
            """, (signature.hex(),event_id,tenant,digest)).fetchone()
            if updated is None:
                updated = conn.execute("SELECT state,receipt_signature FROM eaief_audit.outbox WHERE tenant=%s AND event_id=%s AND event_digest=%s",
                                       (tenant,event_id,digest)).fetchone()
            return self._confirmed(receipt, updated)
