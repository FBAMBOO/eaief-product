"""Three-party approval of an isolated append-marker at its authoritative SQLite source."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785


ROLES = ("requester", "approver", "executor")
REQUEST = {"operation", "tenant", "subject", "target", "environment", "revision", "epoch", "purpose", "effect", "params"}
APPROVAL = {"request", "expires", "from", "signer", "subject", "delegate", "max_quantity"}


def digest(value):
    return sha256(rfc8785.dumps(value)).hexdigest()


def _text(value):
    return (isinstance(value, str) and bool(value.strip()) and len(value) <= 256
            and not any(0xd800 <= ord(char) <= 0xdfff for char in value))


def _positive(value):
    return type(value) is int and 0 < value <= 2**53-1


def provision(path, tenant, target, epoch, revision, keys, *, enabled=True):
    """Trusted source administration. Replacement or withdrawal advances the stored source version."""
    if (not all(_text(x) for x in (tenant,target)) or not all(_positive(i) for i in (epoch,revision))
            or type(enabled) is not bool or set(keys) != set(ROLES)):
        raise ValueError("Invalid approval policy")
    public = tuple(keys[role] for role in ROLES)
    if not all(isinstance(key, bytes) and len(key)==32 for key in public) or len(set(public)) != 3:
        raise ValueError("Three distinct Ed25519 public keys are required")
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            db.executescript("BEGIN IMMEDIATE;\n" + Path(__file__).with_name("schema.sql").read_text(encoding="utf8")
                             + "\nPRAGMA user_version=1; COMMIT;")
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT epoch,revision,enabled,requester,approver,executor FROM approval_policy "
                             "WHERE tenant=? AND target=?", (tenant,target)).fetchone()
        proposed = (epoch, revision, int(enabled), *public)
        if current == proposed:
            return
        if current and (epoch < current[0] or revision < current[1] or (epoch,revision) == current[:2]):
            raise ValueError("Stale or conflicting source version")
        db.execute("INSERT INTO approval_policy VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(tenant,target) DO UPDATE SET "
                   "epoch=excluded.epoch,revision=excluded.revision,enabled=excluded.enabled,requester=excluded.requester,"
                   "approver=excluded.approver,executor=excluded.executor",(tenant,target,*proposed))


def _consistent(request, approval, request_digest, now):
    if (not isinstance(request, dict) or set(request)!=REQUEST or not isinstance(approval, dict) or set(approval)!=APPROVAL
            or not isinstance(request["params"],dict) or set(request["params"])!={"quantity"}
            or not all(_text(request[k]) for k in ("operation","tenant","target"))
            or not all(_positive(x) for x in (request["epoch"],request["revision"],request["params"]["quantity"],approval["max_quantity"]))
            or not all(type(x) is int for x in (now,approval["from"],approval["expires"]))):
        return False
    return (request["environment"]=="isolated-sim" and request["purpose"]=="bounded-test" and request["effect"]=="append-marker"
            and approval["request"]==request_digest and approval["from"] <= now < approval["expires"]
            and request["subject"]==approval["subject"]=="requester" and approval["signer"]=="approver"
            and approval["delegate"]=="executor" and request["params"]["quantity"]<=approval["max_quantity"]<=10)


def withdraw(path, tenant, target, approval):
    """Source administrator withdraws one exact approval and retains its durable digest."""
    approval_sha = digest(approval)
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=rw", uri=True, timeout=5)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM approval_policy WHERE tenant=? AND target=?", (tenant,target)).fetchone():
            raise ValueError("Unknown approval source")
        db.execute("INSERT OR IGNORE INTO approval_withdrawal VALUES(?,?,?)", (tenant,target,approval_sha))


class ApprovalService:
    """Submit to one nominated local source. Its administrator owns the role keys and trusted clock."""
    def __init__(self, path, *, clock=None):
        self.source = Path(path).resolve()
        self.clock = clock if clock is not None else lambda: int(time.time())

    def submit(self, request, approval, *, request_signature, approval_signature, dispatch_signature):
        # Only a pre-provisioned source can accept. A missing source must not create an empty database.
        try:
            with closing(sqlite3.connect(self.source.as_uri()+"?mode=rw", uri=True, timeout=5)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                request_sha = approval_sha = None
                outcome = "denied"
                try:
                    request_sha = digest(request)
                    approval_sha = digest(approval)
                    if _consistent(request,approval,request_sha,self.clock()):
                        state = db.execute("SELECT epoch,revision,enabled,requester,approver,executor FROM approval_policy "
                                           "WHERE tenant=? AND target=?", (request["tenant"],request["target"])).fetchone()
                        withdrawn = db.execute("SELECT 1 FROM approval_withdrawal WHERE tenant=? AND target=? AND approval_sha256=?",
                                               (request["tenant"],request["target"],approval_sha)).fetchone()
                        if not withdrawn and state and state[:3] == (request["epoch"],request["revision"],1):
                            messages = (request,approval,{"approval":approval_sha,"request":request_sha})
                            signatures = (request_signature, approval_signature, dispatch_signature)
                            for key,message,signature in zip(state[3:],messages,signatures):
                                Ed25519PublicKey.from_public_bytes(key).verify(signature,rfc8785.dumps(message))
                            scope = (request["tenant"],request["operation"])
                            result = (request["target"],request_sha,approval_sha,request["params"]["quantity"])
                            added = db.execute("INSERT INTO approval_effect VALUES(?,?,?,?,?,?) ON CONFLICT(tenant,operation) DO NOTHING",
                                               (*scope,*result)).rowcount
                            if added:
                                outcome = "committed"
                            else:
                                previous = db.execute("SELECT target,request_sha256,approval_sha256,quantity FROM approval_effect "
                                                      "WHERE tenant=? AND operation=?",scope).fetchone()
                                if previous == result:
                                    outcome = "already-committed"
                except (ValueError, TypeError, InvalidSignature, OverflowError):
                    outcome = "denied"
                audit_key = request if isinstance(request,dict) else {}
                tenant, operation = (audit_key.get(k) for k in ("tenant","operation"))
                db.execute("INSERT INTO approval_audit(tenant,operation,request_sha256,approval_sha256,outcome) VALUES(?,?,?,?,?)",
                           (tenant if _text(tenant) else None, operation if _text(operation) else None,request_sha,approval_sha,outcome))
                return outcome
        except sqlite3.Error:
            # SQLite rolls back effect and audit together, including commit failures.
            return "unavailable"
