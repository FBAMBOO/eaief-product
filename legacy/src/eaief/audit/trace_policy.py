"""Bind analytical trace requirements to an independently provisioned task authority."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785


APPLICATION_ID = 0x45415452
REQUIRED_KINDS = frozenset(("source","evidence","contract","policy","plan","tool","artifact","context","validation"))
FIELDS = ("tenant","kind","id","revision","producer","sha256")


def _pins(refs, tenant):
    if not isinstance(refs,list):
        raise ValueError("Analytical trace requires a versioned origin list")
    pins=set()
    subjects=set()
    for r in refs:
        if (not isinstance(r,dict) or r.get("tenant")!=tenant
                or any(not isinstance(r.get(k),str) or not r[k] for k in ("kind","id","producer"))
                or type(r.get("revision")) is not int or r["revision"]<1
                or not isinstance(r.get("sha256"),str) or len(r["sha256"])!=64
                or any(c not in "0123456789abcdef" for c in r["sha256"])):
            raise ValueError("Invalid analytical origin binding")
        subject=(r["kind"],r["id"],r["revision"])
        if subject in subjects: raise ValueError("Duplicate analytical origin")
        subjects.add(subject)
        pins.add(tuple(r[k] for k in FIELDS))
    return pins


def _verify(document,signature,public_key,identity):
    if (not isinstance(document,dict) or set(document)!={"tenant","task","id","profile","origins"}
            or document.get("profile")!="analytical/v1" or tuple(document.get(k) for k in ("tenant","task","id"))!=identity
            or not all(isinstance(v,str) and v for v in identity)):
        raise ValueError("Invalid analytical trace policy")
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature,rfc8785.dumps(document))
    except InvalidSignature as exc:
        raise ValueError("Unverified analytical trace policy") from exc
    pins=_pins(document["origins"],identity[0])
    if not REQUIRED_KINDS.issubset({p[1] for p in pins}):
        raise ValueError("Incomplete analytical trace policy")
    return pins


def provision_analytical_authority(database,tenant,task,public_key):
    """Archive administrator operation. An existing task's verification key is immutable."""
    if not all(isinstance(k,str) and k for k in (tenant,task)):raise ValueError("Expected tenant and task")
    Ed25519PublicKey.from_public_bytes(public_key)
    with closing(sqlite3.connect(Path(database).resolve().as_uri()+"?mode=rw",uri=True)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA application_id").fetchone()[0] not in (0,APPLICATION_ID):
            raise ValueError("Unexpected trace archive type")
        db.execute("SELECT tenant,task,id FROM claim_grant LIMIT 0")
        db.execute("CREATE TABLE IF NOT EXISTS trace_authority(tenant TEXT NOT NULL,task TEXT NOT NULL,"
                   "public_key BLOB NOT NULL,PRIMARY KEY(tenant,task))")
        db.execute("CREATE TABLE IF NOT EXISTS trace_policy(tenant TEXT NOT NULL,task TEXT NOT NULL,id TEXT NOT NULL,"
                   "document BLOB NOT NULL,signature BLOB NOT NULL,PRIMARY KEY(tenant,task,id))")
        for table in ("trace_authority","trace_policy"):
            for op in ("UPDATE","DELETE"):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS lock_{table}_{op} BEFORE {op} ON {table} "
                           "BEGIN SELECT RAISE(ABORT,'Sealed trace binding'); END")
        db.execute("""CREATE TRIGGER IF NOT EXISTS lock_trace_authority_key BEFORE INSERT ON trace_authority
            WHEN EXISTS(SELECT 1 FROM trace_authority WHERE tenant=NEW.tenant AND task=NEW.task AND public_key<>NEW.public_key)
            BEGIN SELECT RAISE(ABORT,'Sealed trace authority'); END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS lock_trace_policy_subject BEFORE INSERT ON trace_policy
            WHEN EXISTS(SELECT 1 FROM trace_policy WHERE tenant=NEW.tenant AND task=NEW.task AND id=NEW.id
                 AND (document<>NEW.document OR signature<>NEW.signature))
            BEGIN SELECT RAISE(ABORT,'Sealed trace policy'); END""")
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.execute("INSERT OR IGNORE INTO trace_authority VALUES(?,?,?)",(tenant,task,public_key))
        if db.execute("SELECT public_key FROM trace_authority WHERE tenant=? AND task=?",(tenant,task)).fetchone()!=(public_key,):
            raise ValueError("Task already bound to a different trace authority")


def register_analytical_policy(database,document,signature):
    """Install a signed policy once for this output. Retry of the identical policy is idempotent."""
    if not isinstance(document,dict):raise ValueError("Invalid analytical trace policy")
    identity=tuple(document.get(k) for k in ("tenant","task","id"))
    with closing(sqlite3.connect(Path(database).resolve().as_uri()+"?mode=rw",uri=True)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT public_key FROM trace_authority WHERE tenant=? AND task=?",identity[:2]).fetchone()
        if not row:raise ValueError("No analytical task authority")
        _verify(document,signature,row[0],identity)
        raw=rfc8785.dumps(document)
        db.execute("INSERT OR IGNORE INTO trace_policy VALUES(?,?,?,?,?)",(*identity,raw,signature))
        if db.execute("SELECT document,signature FROM trace_policy WHERE tenant=? AND task=? AND id=?",identity).fetchone()!=(raw,signature):
            raise ValueError("Output already bound to a different analytical policy")


def check_analytical_policy(db,tenant,task,claim_id,claim):
    """Read the authority and claim in the same SQLite snapshot as the existing role grant."""
    if db.execute("PRAGMA application_id").fetchone()[0]!=APPLICATION_ID:
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name IN ('trace_authority','trace_policy') LIMIT 1").fetchone():
            raise ValueError("Managed trace archive marker mismatch")
        return
    row=db.execute("SELECT public_key FROM trace_authority WHERE tenant=? AND task=?",(tenant,task)).fetchone()
    if not row:return
    identity=(tenant,task,claim_id)
    policy=db.execute("SELECT document,signature FROM trace_policy WHERE tenant=? AND task=? AND id=?",identity).fetchone()
    if not policy:raise ValueError("Required analytical trace policy is unavailable")
    required=_verify(json.loads(policy[0]),policy[1],row[0],identity)
    if not required.issubset(_pins(claim.get("evidence"),tenant)):
        raise ValueError("Required analytical origin or version is missing")
