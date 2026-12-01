"""Tenant-bound loopback projection of the approved public_id and revision fields."""
from contextlib import closing, contextmanager
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import secrets
from threading import RLock

import psycopg

from eaief.storage import LocalTenantStore


def _hash(value):
    return sha256(json.dumps(value,ensure_ascii=True,allow_nan=False,sort_keys=True,
                             separators=(",",":")).encode("ascii")).hexdigest()


class BoundaryPool:
    """One physical session exclusively serves its authenticated tenant. Create a new pool for a new login."""
    def __init__(self, *, port, database, login, password, receiver_port):
        if type(receiver_port) is not int or not 1<=receiver_port<=65535:
            raise ValueError("An explicit local receiver port is required")
        self._connection_options=dict(port=port,database=database,login=login)
        self._lock=RLock()
        self._store=None
        self._receiver_port=receiver_port
        self._tenant=login
        self.rotate_password(password)

    def rotate_password(self,password):
        """Retire the old session before opening a freshly authenticated connection for the same tenant."""
        with self._lock:
            self.close()
            self._store=LocalTenantStore(**self._connection_options,password=password)
            try:
                with self._session():
                    pass
            except BaseException:
                self.close()
                raise

    @contextmanager
    def _session(self):
        with self._lock:
            if self._store is None:
                raise PermissionError("The authenticated boundary session is closed")
            with self._store._session() as db:
                self._verify_tables(db)
                yield db

    @staticmethod
    def _verify_tables(db):
        ok=db.execute("""
                    SELECT count(*)=4 AND bool_and(relrowsecurity AND relforcerowsecurity
                        AND NOT pg_has_role(current_user,relowner,'MEMBER'))
                        AND (SELECT rolcanlogin AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp())
                             FROM pg_roles WHERE rolname=session_user)
                        AND NOT has_any_column_privilege(current_user,'eaief_security.permit','INSERT,UPDATE')
                        AND NOT has_table_privilege(current_user,'eaief_security.permit','DELETE,TRUNCATE')
                        AND NOT has_table_privilege(current_user,'eaief_security.intent','UPDATE,DELETE,TRUNCATE')
                        AND NOT has_table_privilege(current_user,'eaief_security.decision','UPDATE,DELETE,TRUNCATE')
                        AND NOT has_table_privilege(current_user,'eaief_security.replay','UPDATE,DELETE,TRUNCATE')
                    FROM pg_class WHERE oid IN ('eaief_security.permit'::regclass,
                        'eaief_security.intent'::regclass,'eaief_security.decision'::regclass,'eaief_security.replay'::regclass)
                """).fetchone()
        if ok != (True,):
            raise PermissionError("Boundary tables are outside the authenticated pool profile")

    def deliver(self, trace, *, tenant, source_key, item_id, revision, epoch, purpose, fields):
        valid_trace=isinstance(trace,str) and 1<=len(trace)<=256
        sealed_trace=_hash([self._tenant,trace]) if valid_trace else secrets.token_hex(32)
        valid_int=lambda n:type(n) is int and 1<=n<2**53
        valid=(valid_trace and tenant==self._tenant and all(isinstance(v,str) and v for v in (source_key,item_id,purpose))
               and valid_int(revision) and valid_int(epoch) and isinstance(fields,(tuple,list))
               and list(fields)==["public_id","revision"])
        try:
            binding=_hash([tenant,source_key,item_id,revision,epoch,purpose,fields])
        except (TypeError,ValueError,OverflowError):
            binding,valid=_hash(["invalid request"]),False
        # Commit the redacted intent first, including for malformed or explicit-deny requests.
        try:
            with self._session() as db:
                added=db.execute("""INSERT INTO eaief_security.intent(trace,binding,requested_epoch) VALUES(%s,%s,%s)
                                    ON CONFLICT DO NOTHING RETURNING trace""",
                                 (sealed_trace,binding,epoch if valid_int(epoch) else None)).fetchone()
                if added is None:
                    prior=db.execute("""SELECT i.binding,d.disposition FROM eaief_security.intent i
                        LEFT JOIN eaief_security.decision d ON i.tenant=d.tenant AND i.trace=d.trace AND d.phase='result'
                        WHERE i.tenant=session_user AND i.trace=%s""",(sealed_trace,)).fetchone()
                    conflict=not prior or prior[0]!=binding
                    db.execute("INSERT INTO eaief_security.replay(trace,binding,disposition) VALUES(%s,%s,%s)",
                               (sealed_trace,binding,"conflict" if conflict else "duplicate"))
                    if conflict:
                        return "conflict"
                    return prior[1] or "unknown"
        except psycopg.Error:
            return "audit_unavailable"
        except PermissionError:
            return "untrusted_role"
        try:
            with self._session() as db:
                rules={r[0]:r[1:] for r in db.execute("""SELECT boundary,source_key,item_id,revision,epoch,purpose,
                    fields,enabled,expires_at>clock_timestamp() FROM eaief_security.current_rules()""")}
                allowed=True
                for phase in ("source","egress"):
                    rule=rules.get(phase)
                    ok=bool(valid and rule and rule[:5]==(source_key,item_id,revision,epoch,purpose) and
                            set(fields)<=set(rule[5]) and rule[6] and rule[7])
                    db.execute("""INSERT INTO eaief_security.decision(trace,phase,disposition,authority_epoch)
                        VALUES(%s,%s,%s,%s)""",(sealed_trace,phase,"allow" if ok else "deny",rule[3] if rule else None))
                    allowed=allowed and ok
                result="deny"
                if allowed:
                    row=db.execute("""SELECT payload->'public_id' FROM eaief_store.item_revision WHERE
                        tenant=session_user AND source_key=%s AND item_id=%s AND revision=%s""",
                                   (source_key,item_id,revision)).fetchone()
                    current=db.execute("""SELECT count(*)=2 AND bool_and(expires_at>clock_timestamp())
                        FROM eaief_security.permit WHERE tenant=session_user""").fetchone()
                    if row and isinstance(row[0],str) and current==(True,):
                        result=self._send(sealed_trace,row[0],revision)
                db.execute("INSERT INTO eaief_security.decision(trace,phase,disposition) VALUES(%s,'result',%s)",
                           (sealed_trace,result))
                return result
        except psycopg.Error:
            return "unknown"
        except PermissionError:
            return "untrusted_role"

    def _send(self, trace, public_id, revision):
        packet=json.dumps(dict(trace=trace,public_id=public_id,revision=revision),separators=(",",":")).encode()
        try:
            with closing(HTTPConnection("127.0.0.1",self._receiver_port,timeout=3)) as net:
                net.request("POST","/observation",packet,{"Content-Type":"application/json"})
                reply=net.getresponse()
                receipt=reply.read(65)
            return "sent" if reply.status==200 and receipt==sha256(packet).hexdigest().encode() else "unknown"
        except (OSError,HTTPException):
            return "unknown"

    def close(self):
        with self._lock:
            if self._store is not None:
                self._store.close()
                self._store=None

    def __enter__(self):
        return self

    def __exit__(self,*exc):
        self.close()
