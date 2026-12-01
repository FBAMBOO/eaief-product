"""Source-conditional local quantity operations and an independently readable broker journal."""
from contextlib import closing
from hashlib import sha256
import json
import re
import sqlite3
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import psycopg
import rfc8785


FIELDS={"tenant","actor","target","intent","operation","value","revision","epoch","fence","plan_sha256","environment","purpose"}
def pin(value):
    return sha256(rfc8785.dumps(value)).hexdigest()


def check(ok,message):
    if not ok:raise ValueError(message)


def typed(q):
    check(isinstance(q,dict) and q.get("operation") in ("set_quantity","compensate"),"Unsupported source operation")
    names=FIELDS|({"compensates"} if q["operation"]=="compensate" else set())
    check(set(q)==names and all(type(q[k]) is str and 0<len(q[k].strip())<=256 for k in names-{"value","revision","epoch","fence"}),
          "Invalid operation identity")
    check(all(type(q[k]) is int and 0<q[k]<=2147483647 for k in ("revision","epoch","fence"))
          and type(q["value"]) is int and 0<=q["value"]<=2147483647 and re.fullmatch(r"[a-f0-9]{64}",q["plan_sha256"])
          and q["environment"]=="SIM" and q["purpose"]=="bounded-test","Unqualified source input")
    if q["operation"]=="compensate":check(q["compensates"]!=q["intent"],"Separate compensation intent required")


class ConditionalSource:
    """Use different PostgreSQL credentials for the write decision and independent readback."""
    def __init__(self,connect,observe,token,*,clock=time.time):
        self.connect,self.observe,self.clock=connect,observe,clock
        self.token=sha256(token.encode()).hexdigest()

    def _identity(self,db,tenant,lock=False):
        row=db.execute("SELECT principal FROM eaief_exec.actors WHERE token_hash=%s AND tenant=%s AND enabled"+
                       (" FOR SHARE" if lock else ""),(self.token,tenant)).fetchone()
        if not row:raise PermissionError("No current source identity")
        return row[0]

    def identity(self,tenant):
        with self.observe() as db:return self._identity(db,tenant)

    def can_read(self,tenant,target,actor):
        with self.observe() as db:
            if self._identity(db,tenant)!=actor or not db.execute(
                    "SELECT 1 FROM eaief_exec.targets WHERE tenant=%s AND id=%s AND executor=%s AND enabled",
                    (tenant,target,actor)).fetchone():
                raise PermissionError("Current source resource unavailable")

    def submit(self,q,proof):
        typed(q)
        digest=pin(q)
        with self.connect() as db,db.transaction():
            if self._identity(db,q["tenant"],True)!=q["actor"]:raise PermissionError("Different source actor")
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(q["tenant"]+"\x1f"+q["intent"],))
            row=db.execute("""SELECT value,revision,epoch,fence,executor,approver,approval_key,plan_sha256,enabled
                         FROM eaief_exec.targets WHERE tenant=%s AND id=%s FOR UPDATE""",(q["tenant"],q["target"])).fetchone()
            if (not row or not row[8] or (q["epoch"],q["fence"],q["actor"],q["plan_sha256"])!=(row[2],row[3],row[4],row[7])
                    or not isinstance(proof,dict) or set(proof)!={"body","signature"}):
                return "denied"
            statement=proof["body"]
            if (not isinstance(statement,dict) or set(statement)!={"request_sha256","validator_sha256","signer","from","until"}
                    or statement["request_sha256"]!=digest or statement["signer"]!=row[5] or statement["signer"]==q["actor"]
                    or not isinstance(statement["validator_sha256"],str) or not re.fullmatch(r"[a-f0-9]{64}",statement["validator_sha256"])
                    or type(statement["from"]) is not int or type(statement["until"]) is not int
                    or not statement["from"]<=self.clock()<statement["until"]):
                return "denied"
            try:Ed25519PublicKey.from_public_bytes(bytes(row[6])).verify(bytes.fromhex(proof["signature"]),rfc8785.dumps(statement))
            except (ValueError,TypeError,InvalidSignature):return "denied"
            if db.execute("SELECT 1 FROM eaief_exec.withdrawals WHERE tenant=%s AND id=%s AND approval_sha256=%s",
                          (q["tenant"],q["target"],pin(statement))).fetchone():return "denied"
            previous=db.execute("SELECT request_sha256 FROM eaief_exec.receipts WHERE tenant=%s AND intent=%s",(q["tenant"],q["intent"])).fetchone()
            if previous:return "previous" if previous[0]==digest else "denied"
            if q["revision"]!=row[1]:return "denied"
            prior=q.get("compensates")
            if prior:
                original=db.execute("SELECT id,operation,before_value,after_value,revision FROM eaief_exec.receipts WHERE tenant=%s AND intent=%s",
                                    (q["tenant"],prior)).fetchone()
                if original!=(q["target"],"set_quantity",q["value"],row[0],row[1]):return "denied"
            db.execute("UPDATE eaief_exec.targets SET value=%s,revision=revision+1 WHERE tenant=%s AND id=%s",
                       (q["value"],q["tenant"],q["target"]))
            db.execute("INSERT INTO eaief_exec.receipts VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                       (q["tenant"],q["intent"],q["target"],q["operation"],q["actor"],digest,pin(statement),row[0],q["value"],row[1]+1,prior))
            return "accepted"

    def witness(self,q):
        typed(q)
        with self.observe() as db,db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            if self._identity(db,q["tenant"])!=q["actor"]:raise PermissionError("Different source actor")
            row=db.execute("SELECT value,revision,epoch,fence,executor,enabled FROM eaief_exec.targets WHERE tenant=%s AND id=%s",
                           (q["tenant"],q["target"])).fetchone()
            if not row or not row[5] or row[4]!=q["actor"]:raise PermissionError("Source resource unavailable")
            receipt=db.execute("SELECT request_sha256,after_value,revision FROM eaief_exec.receipts WHERE tenant=%s AND intent=%s",
                               (q["tenant"],q["intent"])).fetchone()
            return {"receipt":list(receipt) if receipt else None,"source":list(row[:4])}


class Broker:
    def __init__(self,journal_path,source,validation_reopen,*,clock=time.time):
        self.path,self.source,self.validation_reopen,self.clock=journal_path,source,validation_reopen,clock
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs(tenant TEXT,intent TEXT,source_pin TEXT NOT NULL,request BLOB NOT NULL,
                    actor TEXT NOT NULL,created INTEGER NOT NULL,state TEXT NOT NULL,owner TEXT NOT NULL,PRIMARY KEY(tenant,intent));
                CREATE TABLE IF NOT EXISTS phases(seq INTEGER PRIMARY KEY,tenant TEXT,intent TEXT,phase TEXT,at INTEGER);
            """)

    def _phase(self,q,stage,allowed):
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            prior=db.execute("SELECT state FROM jobs WHERE tenant=? AND intent=?",(q["tenant"],q["intent"])).fetchone()
            if prior and prior[0] in allowed:
                db.execute("UPDATE jobs SET state=? WHERE tenant=? AND intent=?",(stage,q["tenant"],q["intent"]))
                db.execute("INSERT INTO phases(tenant,intent,phase,at) VALUES(?,?,?,?)",(q["tenant"],q["intent"],stage,int(self.clock())))
                return stage
            return prior[0] if prior else None

    def status(self,tenant,intent):
        actor=self.source.identity(tenant)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN")
            row=db.execute("SELECT actor,created,state,owner,request,source_pin FROM jobs WHERE tenant=? AND intent=?",(tenant,intent)).fetchone()
            if row is None:return None
            if row[0]!=actor:raise PermissionError("Intent belongs to a different source actor")
            q=json.loads(row[4])
            self.source.can_read(tenant,q["target"],actor)
            history=[dict(phase=x,at=t) for x,t in db.execute("SELECT phase,at FROM phases WHERE tenant=? AND intent=? ORDER BY seq",(tenant,intent))]
            return dict(tenant=tenant,intent=intent,target=q["target"],operation=q["operation"],state=row[2],owner=row[3],
                        age_seconds=max(0,int(self.clock())-row[1]),source_sha256=row[5],history=history)

    def submit(self,q,validation_ref,proof):
        typed(q)
        actor=self.source.identity(q["tenant"])
        if q["actor"]!=actor:raise PermissionError("Source session differs from operation")
        # The approved native operation is independently validated by M09 and bound to the current request.
        verified=self.validation_reopen(validation_ref)
        val=verified["validation"]
        expected=dict(tenant=q["tenant"],kind="artifact",id=pin(q),revision=1)
        if (verified["reference"]!=validation_ref or type(val["subject_ref"].get("revision")) is not int
                or val["status"]!="pass" or val["producer_ref"]!=q["tenant"]+":M09"
                or rfc8785.dumps(val["subject_ref"])!=rfc8785.dumps(expected) or not isinstance(proof,dict)
                or not isinstance(proof.get("body"),dict) or proof["body"].get("validator_sha256")!=pin(validation_ref)):
            raise PermissionError("No current validation of this exact source intent")
        key=(q["tenant"],q["intent"])
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT source_pin,state,actor,request FROM jobs WHERE tenant=? AND intent=?",key).fetchone()
            if row:
                if row[2]!=actor:raise PermissionError("Intent belongs to a different source actor")
                self.source.can_read(q["tenant"],json.loads(row[3])["target"],actor)
                if row[0]!=pin(q):raise ValueError("Immutable intent already assigned")
                return row[1]
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)",(*key,pin(q),rfc8785.dumps(q),actor,int(self.clock()),"in_flight",actor))
            db.execute("INSERT INTO phases(tenant,intent,phase,at) VALUES(?,?,?,?)",(*key,"intent_recorded",int(self.clock())))
            db.execute("INSERT INTO phases(tenant,intent,phase,at) VALUES(?,?,?,?)",(*key,"in_flight",int(self.clock())))
        try:reply=self.source.submit(q,proof)
        except (OSError,psycopg.Error):
            return self._phase(q,"unknown_effect",{"in_flight"})
        phase={"previous":"accepted","accepted":"accepted","denied":"denied"}.get(reply,"unknown_effect")
        return self._phase(q,phase,{"in_flight"})

    def readback(self,tenant,intent):
        state=self.status(tenant,intent)
        if not state:return None
        with closing(sqlite3.connect(self.path)) as db:
            q=json.loads(db.execute("SELECT request FROM jobs WHERE tenant=? AND intent=?",(tenant,intent)).fetchone()[0])
        observed=self.source.witness(q)
        rec=observed["receipt"]
        if rec and rec==[pin(q),q["value"],q["revision"]+1] and observed["source"][:2]==rec[1:]:
            self._phase(q,"completed",{"in_flight","unknown_effect","accepted"})
            self._phase(q,"verified",{"completed"})
        return self.status(tenant,intent)

    def compensate(self,q,validation_ref,proof):
        check(isinstance(q,dict) and q.get("operation")=="compensate","A separate compensation operation is required")
        return self.submit(q,validation_ref,proof)

