"""Single-host budget reservation and human-wait experiment, with durable effect uncertainty."""
from contextlib import closing, contextmanager
import json
import sqlite3


@contextmanager
def transaction(path):
    with closing(sqlite3.connect(path,timeout=10)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        yield db


class Queue:
    def __init__(self,path):
        self.path=path

    def initialize(self,limits):
        with transaction(self.path) as db:
            db.executescript("""
                CREATE TABLE accounts(unit PRIMARY KEY, capacity INTEGER NOT NULL, held INTEGER DEFAULT 0,
                    spent INTEGER DEFAULT 0, CHECK(held>=0 AND spent>=0 AND held+spent<=capacity));
                CREATE TABLE steps(id PRIMARY KEY, prompt, needs, dependencies, actor, revision INTEGER, state,
                    fence INTEGER, lease_to INTEGER, question, question_until INTEGER, intent, cancel INTEGER DEFAULT 0);
                CREATE TABLE reservations(step,unit,amount INTEGER CHECK(amount>0),PRIMARY KEY(step,unit));
                CREATE TABLE events(seq INTEGER PRIMARY KEY,step,revision INTEGER,state,detail,
                    UNIQUE(step,revision));
                CREATE TABLE cancel_requests(step,revision INTEGER,phase,requested_at INTEGER,PRIMARY KEY(step,revision));
            """)
            for unit,n in limits.items():
                if type(n) is not int or n<=0:raise ValueError("invalid capacity")
                db.execute("INSERT INTO accounts(unit,capacity) VALUES(?,?)",(unit,n))

    @staticmethod
    def transition(db,key,target,detail):
        db.execute("UPDATE steps SET revision=revision+1,state=? WHERE id=?",(target,key))
        db.execute("INSERT INTO events(step,revision,state,detail) SELECT id,revision,state,? FROM steps WHERE id=?",
                   (detail,key))

    def add(self,key,prompt,needs,dependencies=(),actor="fixture-owner"):
        if not prompt or not needs or any(type(v) is not int or v<=0 for v in needs.values()):
            raise ValueError("missing prompt or invalid budget")
        with transaction(self.path) as db:
            if not set(needs)<=set(r[0] for r in db.execute("SELECT unit FROM accounts")):
                raise ValueError("unregistered unit")
            if key in dependencies or not set(dependencies)<=set(r[0] for r in db.execute("SELECT id FROM steps")):
                raise ValueError("unregistered prerequisite")
            db.execute("INSERT INTO steps(id,prompt,needs,dependencies,actor,revision,state,fence) VALUES(?,?,?,?,?,0,'planned',0)",
                       (key,prompt,json.dumps(needs),json.dumps(dependencies),actor))
            self.transition(db,key,"blocked" if dependencies else "ready","registered")

    def unblock(self,key):
        with transaction(self.path) as db:
            rec=db.execute("SELECT * FROM steps WHERE id=?",(key,)).fetchone()
            if (rec["state"]!="blocked" or rec["question"] or rec["cancel"] or any(
                    db.execute("SELECT state FROM steps WHERE id=?",(dep,)).fetchone()[0]!="completed"
                    for dep in json.loads(rec["dependencies"]))):return False
            self.transition(db,key,"ready","dependencies checked")
            return True

    def claim(self,key,expected,now,ttl):
        if any(type(v) is not int for v in (expected,now,ttl)) or ttl<=0:return None
        with transaction(self.path) as db:
            rec=db.execute("SELECT * FROM steps WHERE id=?",(key,)).fetchone()
            if rec["state"]!="ready" or rec["revision"]!=expected:return None
            amounts=json.loads(rec["needs"])
            for unit,n in amounts.items():
                available=db.execute("SELECT capacity-held-spent FROM accounts WHERE unit=?",(unit,)).fetchone()[0]
                if available<n:return None
            for unit,n in amounts.items():
                db.execute("UPDATE accounts SET held=held+? WHERE unit=?",(n,unit))
                db.execute("INSERT INTO reservations VALUES(?,?,?)",(key,unit,n))
            db.execute("UPDATE steps SET fence=fence+1,lease_to=? WHERE id=?",(now+ttl,key))
            self.transition(db,key,"running","reserved")
            return rec["fence"]+1

    @staticmethod
    def release(db,key,spent):
        for unit,n in db.execute("SELECT unit,amount FROM reservations WHERE step=?",(key,)).fetchall():
            db.execute("UPDATE accounts SET held=held-?,spent=spent+? WHERE unit=?",(n,n if spent else 0,unit))
        db.execute("DELETE FROM reservations WHERE step=?",(key,))

    def pause(self,key,expected,question,expires):
        with transaction(self.path) as db:
            rec=db.execute("SELECT state,revision FROM steps WHERE id=?",(key,)).fetchone()
            if type(expected) is not int or type(expires) is not int or tuple(rec)!=("ready",expected) or not question:return False
            db.execute("UPDATE steps SET question=?,question_until=? WHERE id=?",(question,expires,key))
            self.transition(db,key,"blocked","waiting_human")
            return True

    def answer(self,key,expected,prompt,question,actor,now):
        with transaction(self.path) as db:
            rec=db.execute("SELECT * FROM steps WHERE id=?",(key,)).fetchone()
            if (not rec["question"] or type(expected) is not int or type(now) is not int or
                (rec["revision"],rec["prompt"],rec["question"],rec["actor"],rec["state"])!=(expected,prompt,question,actor,"blocked")
                or now>=rec["question_until"]):return False
            db.execute("UPDATE steps SET question=NULL,question_until=NULL WHERE id=?",(key,))
            self.transition(db,key,"ready","human response bound to source revision")
            return True

    def start_effect(self,key,fence,now,intent):
        with transaction(self.path) as db:
            rec=db.execute("SELECT * FROM steps WHERE id=?",(key,)).fetchone()
            if (type(fence) is not int or type(now) is not int or not intent or rec["state"]!="running"
                    or rec["intent"] or rec["fence"]!=fence or now>=rec["lease_to"]):return False
            db.execute("UPDATE steps SET intent=? WHERE id=?",(intent,key))
            self.transition(db,key,"reconciling","durable intent before sending")
            return True

    def cancel_or_expire(self,key,now,cancel=False):
        with transaction(self.path) as db:
            rec=db.execute("SELECT * FROM steps WHERE id=?",(key,)).fetchone()
            if rec["state"] in ("completed","cancelled","failed") or type(now) is not int or type(cancel) is not bool:return False
            if not cancel and (rec["lease_to"] is None or rec["lease_to"]>now):return False
            if cancel:
                db.execute("INSERT OR IGNORE INTO cancel_requests VALUES(?,?,?,?)",(key,rec["revision"],rec["state"],now))
                db.execute("UPDATE steps SET cancel=1 WHERE id=?",(key,))
            if rec["state"]=="reconciling":return "reconciling"
            self.release(db,key,False)
            self.transition(db,key,"cancelled" if cancel else "blocked","cancelled" if cancel else "lease expired")
            db.execute("UPDATE steps SET lease_to=NULL WHERE id=?",(key,))
            return "cancelled" if cancel else "blocked"

    def reconcile(self,key,source):
        with transaction(self.path) as db:
            rec=db.execute("SELECT * FROM steps WHERE id=?",(key,)).fetchone()
            if rec["state"]!="reconciling":return rec["state"]
            with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as ro:
                receipt=ro.execute("SELECT step,fence FROM effects WHERE intent=?",(rec["intent"],)).fetchone()
            if receipt!=(key,rec["fence"]):return "reconciling"
            self.release(db,key,True)
            self.transition(db,key,"validating","source receipt matched step, fence, intent")
            self.transition(db,key,"completed","verified in independent source")
            return "completed"
