"""Named approvers decide immutable local M10 requests using the native approval source."""
from contextlib import closing
import json
import sqlite3
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import rfc8785
from eaief.approval import digest, _consistent
from eaief.ui import Partial, Stale


descriptor = dict(id="U06",title="Approval inbox",modes=["list","detail"],columns={
    "id":"Approval request","state":"Approval status","digest":"Binding digest","scope":"Authorization scope","parameters":"Actual parameters",
    "risk":"Effects and risks","expires_at":"Deadline","requester":"Requester","revision":"Record version"},
    actions={"approve":"Approve","reject":"Reject","revoke_approval":"Withdraw"})
descriptor["parameters"]={operation:{} for operation in descriptor["actions"]}


class ApprovalInbox:
    descriptor = descriptor

    def __init__(self,source,resolve_public_key,sign_decision,*,clock=time.time):
        self.source=source
        self.resolve_key=resolve_public_key
        self.sign=sign_decision
        self.clock=clock
        with closing(sqlite3.connect(source)) as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS approval_inbox(
                tenant TEXT,id TEXT,target TEXT,request BLOB,grant BLOB,requester TEXT,approver TEXT,
                state TEXT,revision INTEGER,request_signature BLOB,approval_signature BLOB,
                PRIMARY KEY(tenant,id));
                CREATE TABLE IF NOT EXISTS inbox_events(seq INTEGER PRIMARY KEY,tenant,id,revision,state,actor,digest);
            """)

    def enqueue(self,request,grant,request_signature,requester,approver):
        """Authenticated back-end ingestion. The browser supplies neither grant bytes nor principal bindings."""
        ten=request["tenant"];key=request["operation"];target=request["target"]
        with closing(sqlite3.connect(self.source)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            current=self._policy(db,ten,target)
            now=int(self.clock())
            if (not current or current[:3]!=(request["epoch"],request["revision"],1) or requester==approver
                    or self.resolve_key(ten,requester)!=current[3] or self.resolve_key(ten,approver)!=current[4]
                    or not _consistent(request,grant,digest(request),now)):
                raise PermissionError("Inactive or inconsistent source approval request")
            Ed25519PublicKey.from_public_bytes(current[3]).verify(request_signature,rfc8785.dumps(request))
            db.execute("INSERT INTO approval_inbox VALUES(?,?,?,?,?,?,?,'pending',1,?,NULL)",
                       (ten,key,target,rfc8785.dumps(request),rfc8785.dumps(grant),requester,approver,request_signature))
            db.execute("INSERT INTO inbox_events(tenant,id,revision,state,actor,digest) VALUES(?,?,1,'pending',?,?)",
                       (ten,key,requester,digest(grant)))

    @staticmethod
    def _policy(db,tenant,target):
        return db.execute("SELECT epoch,revision,enabled,requester,approver FROM approval_policy WHERE tenant=? AND target=?",(tenant,target)).fetchone()

    def _row(self,db,p,r):
        key,target,req_raw,g_raw,requester,approver,state,revision=r
        native=self._policy(db,p["tenant"],target)
        if p["role"]!="approver" or p["actor"]!=approver or approver==requester or not native or self.resolve_key(p["tenant"],approver)!=native[4]:
            raise PermissionError("Current designated approver required")
        historical=db.execute("SELECT revision,state,actor,digest FROM inbox_events WHERE tenant=? AND id=? ORDER BY seq",
                              (p["tenant"],key)).fetchall()
        expected=historical[0][3] if historical else None
        signatures=db.execute("SELECT request_signature,approval_signature FROM approval_inbox WHERE tenant=? AND id=?",
                              (p["tenant"],key)).fetchone()
        try:
            req=json.loads(req_raw);g=json.loads(g_raw)
            if (not historical or historical[0]!=(1,"pending",requester,expected)
                    or historical[-1][:2]!=(revision,state) or req["tenant"]!=p["tenant"] or req["target"]!=target
                    or req["operation"]!=key or digest(g)!=expected or not _consistent(req,g,digest(req),g["from"])
                    or g["from"]>=g["expires"]):
                raise ValueError("Different sealed request")
            Ed25519PublicKey.from_public_bytes(native[3]).verify(signatures[0],rfc8785.dumps(req))
            if state in ("approved","revoked"):
                Ed25519PublicKey.from_public_bytes(native[4]).verify(signatures[1],rfc8785.dumps(g))
        except (InvalidSignature,ValueError,KeyError,TypeError):
            return dict(id=key,state="stale",revision=revision,digest=expected,scope=p["tenant"]+"/"+target,
                        parameters=None,risk=None,expires_at=None,requester=requester)
        if state in ("pending","approved"):
            if not native[2] or native[:2]!=(req["epoch"],req["revision"]) or native[3]!=self.resolve_key(p["tenant"],requester):
                state="stale"
            elif not g["from"]<=int(self.clock())<g["expires"]:
                state="expired"
            elif db.execute("SELECT 1 FROM approval_withdrawal WHERE tenant=? AND target=? AND approval_sha256=?",(p["tenant"],target,digest(g))).fetchone():
                state="revoked"
        return dict(id=key,state=state,revision=revision,digest=digest(g),scope=p["tenant"]+"/"+target+"/"+req["environment"],
                    parameters=req["params"],risk=req["effect"],expires_at=g["expires"],requester=requester)

    def list(self,principal):
        if principal["role"]!="approver":raise PermissionError("Designated approver role required")
        try:
            with closing(sqlite3.connect(self.source.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                result=[]
                for r in db.execute("SELECT id,target,request,grant,requester,approver,state,revision FROM approval_inbox WHERE tenant=? AND approver=? ORDER BY id",
                                    (principal["tenant"],principal["actor"])):
                    try:result.append(self._row(db,principal,r))
                    except PermissionError:continue
                return result
        except sqlite3.OperationalError as exc:
            raise Partial("Native approval source unavailable") from exc

    def execute(self,principal,operation,record_id,revision,parameters):
        if operation=="decide_approval" and isinstance(parameters,dict) and set(parameters)=={"decision"}:
            operation={"approved":"approve","rejected":"reject"}.get(parameters["decision"]);parameters={}
        if operation not in self.descriptor["actions"] or parameters or type(revision) is not int:
            raise ValueError("Choose an existing request and an immutable decision")
        tenant,actor=principal["tenant"],principal["actor"]
        with closing(sqlite3.connect(self.source)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            r=db.execute("SELECT id,target,request,grant,requester,approver,state,revision FROM approval_inbox WHERE tenant=? AND id=?",
                         (tenant,record_id)).fetchone()
            if not r:raise PermissionError("Approval unavailable")
            current=self._row(db,principal,r)
            if current["revision"]!=revision or current["state"]!=("approved" if operation=="revoke_approval" else "pending"):
                raise Stale("Reload the current decision")
            grant=json.loads(r[3])
            signed=None;new={"approve":"approved","reject":"rejected","revoke_approval":"revoked"}[operation]
            if operation=="approve":
                signed=self.sign(tenant,actor,rfc8785.dumps(grant))
                try:Ed25519PublicKey.from_public_bytes(self._policy(db,tenant,r[1])[4]).verify(signed,rfc8785.dumps(grant))
                except (InvalidSignature,ValueError,TypeError) as exc:raise PermissionError("Source rejected signer") from exc
            if current!=self._row(db,principal,r):
                raise Stale("Source approval changed")
            if operation=="revoke_approval":
                db.execute("INSERT OR IGNORE INTO approval_withdrawal VALUES(?,?,?)",(tenant,r[1],digest(grant)))
            db.execute("UPDATE approval_inbox SET state=?,revision=revision+1,approval_signature=COALESCE(?,approval_signature) WHERE tenant=? AND id=?",
                       (new,signed,tenant,record_id))
            db.execute("INSERT INTO inbox_events(tenant,id,revision,state,actor,digest) VALUES(?,?,?,?,?,?)",
                       (tenant,record_id,revision+1,new,actor,digest(grant)))
            return dict(current,state=new,revision=revision+1)

