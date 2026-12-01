"""Local SIM work-order transfer with source-owned roles, capacity, versioned approvals and effect readback."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from time import time
import math
import sqlite3

import rfc8785

FIELDS={"tenant","order","to_team","expected_revision","policy_epoch","intent","requester"}

def pin(value):
    return sha256(rfc8785.dumps(value)).hexdigest()

def install(path):
    """Provision an empty SIM source; the fixture owner enrolls principals separately."""
    with closing(sqlite3.connect(path)) as db,db:
        db.executescript("""
            CREATE TABLE work_orders(tenant TEXT,id TEXT,team TEXT NOT NULL,revision INTEGER NOT NULL,
                                      PRIMARY KEY(tenant,id));
            CREATE TABLE teams(tenant TEXT,id TEXT,capacity INTEGER NOT NULL CHECK(capacity>=0),PRIMARY KEY(tenant,id));
            CREATE TABLE policy(tenant TEXT PRIMARY KEY,epoch INTEGER NOT NULL);
            CREATE TABLE principals(token TEXT PRIMARY KEY,tenant TEXT NOT NULL,actor TEXT NOT NULL,role TEXT NOT NULL,
                                    enabled INTEGER NOT NULL,expires REAL NOT NULL);
            CREATE TABLE proposals(tenant TEXT,intent TEXT,body_pin TEXT NOT NULL,requester TEXT NOT NULL,PRIMARY KEY(tenant,intent));
            CREATE TABLE approvals(tenant TEXT,intent TEXT,body_pin TEXT NOT NULL,approver TEXT NOT NULL,
                                   expires REAL NOT NULL,PRIMARY KEY(tenant,intent));
            CREATE TABLE effects(tenant TEXT,intent TEXT,body_pin TEXT NOT NULL,order_id TEXT NOT NULL,
                                 old_team TEXT NOT NULL,new_team TEXT NOT NULL,before_revision INTEGER NOT NULL,
                                 after_revision INTEGER NOT NULL,approver TEXT NOT NULL,executor TEXT NOT NULL,
                                 PRIMARY KEY(tenant,intent),UNIQUE(tenant,order_id,after_revision));
        """)

class WorkOrders:
    def __init__(self,path):
        self.path=Path(path).resolve(strict=True)
        self.uri=self.path.as_uri()+"?mode=ro"

    @staticmethod
    def _identity(db,token,tenant,role):
        row=db.execute("SELECT actor FROM principals WHERE token=? AND tenant=? AND role=? AND enabled=1 AND expires>?",
                       (sha256(token.encode()).hexdigest(),tenant,role,time())).fetchone()
        if not row:raise PermissionError("No active SIM work-order capability")
        return row[0]

    @staticmethod
    def _body(request):
        if set(request)!=FIELDS or any(type(request[k]) is not str or not request[k].strip()
            for k in ("tenant","order","to_team","intent","requester")) or any(
            type(request[k]) is not int or request[k]<1 for k in ("expected_revision","policy_epoch")):
            raise ValueError("Invalid SIM transfer request")
        return pin(dict(operation="transfer_work_order",environment="SIM",request=request))

    def prepare(self,token,request):
        digest=self._body(request)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            actor=self._identity(db,token,request["tenant"],"requester")
            if actor!=request["requester"]:raise PermissionError("Request belongs to a different principal")
            key=request["tenant"],request["intent"]
            row=db.execute("SELECT body_pin FROM proposals WHERE tenant=? AND intent=?",key).fetchone()
            if row is None:
                self._eligible(db,request)
                db.execute("INSERT INTO proposals VALUES(?,?,?,?)",(*key,digest,actor))
            elif row!=(digest,):raise ValueError("Intent already denotes a different proposal")
        return digest

    @staticmethod
    def _proposal(db,request,digest):
        row=db.execute("""SELECT 1 FROM proposals q WHERE q.tenant=? AND q.intent=? AND q.body_pin=?
            AND q.requester=? AND EXISTS(SELECT 1 FROM principals p WHERE p.tenant=q.tenant AND p.actor=q.requester
            AND p.role='requester' AND p.enabled=1 AND p.expires>?)""",(request["tenant"],request["intent"],digest,request["requester"],time())).fetchone()
        if not row:raise PermissionError("A current source-authenticated proposal is required")

    def approve(self,token,request,until):
        digest=self._body(request)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            approver=self._identity(db,token,request["tenant"],"approver")
            self._proposal(db,request,digest)
            if approver==request["requester"] or type(until) not in (int,float) or not math.isfinite(until) or not time()<until:
                raise PermissionError("Independent current approval required")
            self._eligible(db,request)
            key=(request["tenant"],request["intent"])
            result=db.execute("SELECT body_pin,approver,expires FROM approvals WHERE tenant=? AND intent=?",key).fetchone()
            if result is None:
                db.execute("INSERT INTO approvals VALUES(?,?,?,?,?)",(*key,digest,approver,until))
            elif result!=(digest,approver,until):
                raise ValueError("An intent already denotes another approval")
        return digest

    @staticmethod
    def _eligible(db,request):
        tenant=request["tenant"]
        current=db.execute("SELECT team,revision FROM work_orders WHERE tenant=? AND id=?",(tenant,request["order"])).fetchone()
        policy=db.execute("SELECT epoch FROM policy WHERE tenant=?",(tenant,)).fetchone()
        cap=db.execute("SELECT capacity FROM teams WHERE tenant=? AND id=?",(tenant,request["to_team"])).fetchone()
        load=db.execute("SELECT COUNT(*) FROM work_orders WHERE tenant=? AND team=?",(tenant,request["to_team"])).fetchone()[0]
        if not current or current[1]!=request["expected_revision"] or policy!=(request["policy_epoch"],):
            raise ValueError("Source revision or policy requires a fresh decision")
        if current[0]==request["to_team"] or cap is None or load>=cap[0]:
            raise ValueError("Target team unavailable or at capacity")
        return current

    def submit(self,token,request):
        digest=self._body(request)
        tenant,order,intent=request["tenant"],request["order"],request["intent"]
        with closing(sqlite3.connect(self.path,timeout=15)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            executor=self._identity(db,token,tenant,"executor")
            old=db.execute("SELECT body_pin FROM effects WHERE tenant=? AND intent=?",(tenant,intent)).fetchone()
            if old is not None:
                if old!=(digest,):raise ValueError("Intent already identifies a different transfer")
                return {"state":"accepted","receipt":digest}
            self._proposal(db,request,digest)
            approval=db.execute("""SELECT a.approver FROM approvals a WHERE a.tenant=? AND a.intent=?
                AND a.body_pin=? AND a.expires>? AND EXISTS (SELECT 1 FROM principals p WHERE p.tenant=a.tenant
                AND p.actor=a.approver AND p.role='approver' AND p.enabled=1 AND p.expires>?)""",
                (tenant,intent,digest,time(),time())).fetchone()
            if not approval or len({approval[0],request["requester"],executor})!=3:
                raise PermissionError("Current independent approval for this operation required")
            team,revision=self._eligible(db,request)
            touched=db.execute("UPDATE work_orders SET team=?,revision=revision+1 WHERE tenant=? AND id=? AND revision=?",
                               (request["to_team"],tenant,order,revision)).rowcount
            if touched!=1:raise RuntimeError("Source changed during transfer")
            db.execute("INSERT INTO effects VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (tenant,intent,digest,order,team,request["to_team"],revision,revision+1,approval[0],executor))
        return {"state":"accepted","receipt":digest}

    def readback(self,token,request):
        """Open a different read-only connection. A generated text field is never proof of an effect."""
        digest=self._body(request)
        with closing(sqlite3.connect(self.uri,uri=True)) as db:
            db.execute("BEGIN")
            self._identity(db,token,request["tenant"],"observer")
            row=db.execute("""SELECT body_pin,old_team,new_team,after_revision FROM effects
                              WHERE tenant=? AND intent=? AND order_id=?""",(request["tenant"],request["intent"],request["order"])).fetchone()
            if not row:return {"state":"unverified","receipt":None}
            if row[0]!=digest:return {"state":"unverified","receipt":None}
            current=db.execute("SELECT team,revision FROM work_orders WHERE tenant=? AND id=?",(request["tenant"],request["order"])).fetchone()
            state="verified" if current==(row[2],row[3]) else "historical_effect"
            return dict(state=state,receipt=digest,order=request["order"],before_team=row[1],after_team=row[2],after_revision=row[3])

    def outcome(self,token,request):
        """Render only what the source currently attests for this exact operation."""
        result=self.readback(token,request)
        if result["state"]=="verified":
            text=f"{result['order']} From {result['before_team']} Transfer {result['after_team']}, Source revised to {result['after_revision']}."
        elif result["state"]=="historical_effect":
            text="There are historical transfer receipts and the current work order status has changed."
        else:text="The current request has no verifiable reassignment effect."
        return dict(result,text=text)
