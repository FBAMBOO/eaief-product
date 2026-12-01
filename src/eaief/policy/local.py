"""Two current-epoch enforcement checks for a synthetic PG source and one loopback mTLS recipient."""
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
import http.client
import ssl

import psycopg
import rfc8785


@dataclass(frozen=True)
class GrantRequest:
    operation_id: str
    tenant: str
    purpose: str
    resource: str
    revision: int
    policy_epoch: int
    source_epoch: int
    fields: tuple


class LocalDelivery:
    """The caller supplies one authenticated fixture session, its restricted DB connection and SDK."""
    def __init__(self, *, subject, db_role, connect, client, receiver_port, tls_context):
        if not tls_context.check_hostname or tls_context.verify_mode != ssl.CERT_REQUIRED:
            raise ValueError("The loopback recipient must be verified")
        self.subject, self.db_role = subject, db_role
        self.connect, self.client = connect, client
        self.port, self.tls = receiver_port, tls_context

    def deliver(self, request, delivery_id):
        # JSON booleans and integral floats do not represent authority revisions.
        valid = (all(type(n) is int and 1 <= n < 2**53 for n in (request.revision, request.policy_epoch, request.source_epoch))
                 and all(isinstance(s, str) and s for s in (request.operation_id,request.tenant,request.purpose,request.resource))
                 and isinstance(request.fields, (tuple,list)) and list(request.fields)==["approved_value"])
        try:
            raw = rfc8785.dumps({**asdict(request), "subject":self.subject, "audience":"SIM-model"})
        except (ValueError, TypeError, UnicodeError):
            raw, valid = b"invalid-local-grant-request", False
        binding = sha256(raw).hexdigest()
        # Commit the intent before any source read or possible disclosure. An interrupted send
        # is never retried blindly. This identifier is shared across both boundary decisions.
        try:
            with self.connect() as db, db.transaction():
                session_role = db.execute("select rolname,rolsuper,rolbypassrls from pg_roles where rolname=current_user").fetchone()
                owns_source = db.execute("select relowner=(select oid from pg_roles where rolname=current_user) "
                                         "from pg_class where oid='pep_source'::regclass").fetchone()[0]
                if session_role != (self.db_role,False,False) or owns_source:
                    return "wrong_database_role"
                inserted = db.execute("insert into pep_intent(tenant,delivery_id,binding,disposition) values(%s,%s,%s,'unknown_effect') "
                                      "on conflict do nothing", (self.client.tenant,delivery_id,binding)).rowcount
                if not inserted:
                    old = db.execute("select binding,disposition from pep_intent where tenant=%s and delivery_id=%s",
                                     (self.client.tenant,delivery_id)).fetchone()
                    if not old or old[0] != binding:
                        return "idempotency_conflict"
                    return "unknown_effect" if old[1]=="unknown_effect" else "duplicate_refused"
        except psycopg.Error:
            return "audit_unavailable"
        try:
            status, operation = self.client.get_operation(request.operation_id)
            admitted = valid and status==200 and operation["tenant"]==self.client.tenant==request.tenant
        except (ValueError, OSError, http.client.HTTPException):
            admitted = False
        try:
            with self.connect() as db, db.transaction():
                # Control-plane updates/revocations change the same rows. Both shared locks span
                # projection and the first possible local disclosure, including recipient readback.
                policies = db.execute(
                    "select boundary, purpose, resource, revision, policy_epoch, source_epoch, allowed_fields, "
                    "enabled and expires_at > clock_timestamp(), audience from pep_grant "
                    "where tenant=%s and subject=%s order by boundary for share",
                    (self.client.tenant, self.subject)).fetchall()
                policy = {row[0]:row[1:] for row in policies}
                permitted = True
                for boundary in ("source","egress"):
                    rule = policy.get(boundary)
                    allow = bool(admitted and rule and rule[0:5]==(request.purpose,request.resource,request.revision,
                                      request.policy_epoch,request.source_epoch)
                                 and set(request.fields)<=set(rule[5]) and rule[6] and rule[7]==("SIM-source" if boundary=="source" else "SIM-model"))
                    db.execute("insert into pep_audit(tenant,delivery_id,boundary,binding,allowed) values(%s,%s,%s,%s,%s)",
                               (self.client.tenant,delivery_id,boundary,binding,allow))
                    permitted = permitted and allow
                result = "denied"
                if permitted:
                    row = db.execute("select approved_value from pep_source where tenant=%s and id=%s and revision=%s",
                                     (request.tenant,request.resource,request.revision)).fetchone()
                    if row:
                        db.execute("insert into pep_read(tenant,delivery_id) values(%s,%s)",(request.tenant,delivery_id))
                        packet = rfc8785.dumps({"delivery_id":delivery_id,"approved_value":row[0]})
                        try:
                            with closing(http.client.HTTPSConnection("127.0.0.1",self.port,context=self.tls,timeout=3)) as net:
                                net.request("POST", "/accept", packet, {"Content-Type":"application/json"})
                                reply = net.getresponse()
                                raw = reply.read()
                                result = "sent" if reply.status==200 and raw==sha256(packet).hexdigest().encode() else "unknown_effect"
                        except (OSError,http.client.HTTPException):
                            result = "unknown_effect"
                db.execute("update pep_intent set disposition=%s where tenant=%s and delivery_id=%s",
                           (result,self.client.tenant,delivery_id))
                return result
        except (psycopg.Error,OSError,http.client.HTTPException):
            return "unknown_effect"
