"""Local multi-unit reservations, bounded waits and reconciliation with the nominated source."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time


def text(value):
    return isinstance(value,str) and bool(value.strip())


def integer(value):
    return type(value) is int and 0 <= value < 2**53


def amounts(values):
    return isinstance(values,dict) and bool(values) and all(text(k) and integer(n) and n>0 for k,n in values.items())


class BudgetLedger:
    """A trusted local worker supplies identity and one tenant-specific ledger and receipt source."""
    def __init__(self,path,source,*,clock=None):
        self.path=Path(path).resolve()
        self.source=Path(source).resolve()
        self.clock=clock if clock is not None else lambda:int(time.time())

    def initialize(self,limits):
        if self.path==self.source or not amounts(limits):
            raise ValueError("Expected separate ledger and source with positive integer capacities")
        with closing(sqlite3.connect(self.path)) as db,db:
            db.executescript("BEGIN IMMEDIATE;\n"+Path(__file__).with_name("schema.sql").read_text(encoding="utf8"))
            db.execute("INSERT INTO origin VALUES(1,?)",(self.source.as_uri(),))
            db.executemany("INSERT INTO accounts(unit,capacity) VALUES(?,?)",limits.items())

    @contextmanager
    def _tx(self):
        with closing(sqlite3.connect(self.path.as_uri()+"?mode=rw",uri=True,timeout=10)) as db,db:
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT source_uri FROM origin WHERE one=1").fetchone()[0]!=self.source.as_uri():
                raise ValueError("Receipt source differs from the registered source")
            now=self.clock()
            if not integer(now):raise ValueError("Invalid trusted clock")
            yield db,now

    @staticmethod
    def _step(db,key):
        return db.execute("SELECT * FROM steps WHERE id=?",(key,)).fetchone()

    @staticmethod
    def _transition(db,key,state,reason,now):
        db.execute("UPDATE steps SET state=?,revision=revision+1 WHERE id=?",(state,key))
        db.execute("INSERT INTO events(step,revision,state,detail,at) SELECT id,revision,state,?,? FROM steps WHERE id=?",
                   (reason,now,key))

    def add(self,step,prompt_text,needs,dependencies=(),actor="fixture-owner"):
        if (not all(text(s) for s in (step,prompt_text,actor)) or not amounts(needs) or
                not isinstance(dependencies,(tuple,list)) or not all(text(v) for v in dependencies) or
                len(set(dependencies))!=len(dependencies) or step in dependencies):
            raise ValueError("Invalid step, dependency, original prompt, principal or budget")
        prompt_ref="sha256:"+sha256(prompt_text.encode("utf8")).hexdigest()
        with self._tx() as (db,now):
            if (not set(needs)<={r[0] for r in db.execute("SELECT unit FROM accounts")} or
                    any(self._step(db,key) is None for key in dependencies)):
                raise ValueError("Unknown unit or prerequisite")
            db.execute("INSERT INTO steps(id,prompt_ref,needs,dependencies,actor) VALUES(?,?,?,?,?)",
                       (step,prompt_ref,json.dumps(needs),json.dumps(dependencies),actor))
            self._transition(db,step,"blocked" if dependencies else "ready","registered",now)
        return prompt_ref

    def unblock(self,step):
        with self._tx() as (db,now):
            row=self._step(db,step)
            if not row or row["state"]!="blocked" or row["question"] or row["cancel"]:return False
            if any(self._step(db,d)["state"]!="completed" for d in json.loads(row["dependencies"])):return False
            self._transition(db,step,"ready","prerequisites satisfied",now)
            return True

    def claim(self,step,revision,worker,ttl):
        if not integer(revision) or not text(worker) or not integer(ttl) or ttl==0:return None
        with self._tx() as (db,now):
            row=self._step(db,step)
            if not row or row["revision"]!=revision or row["state"]!="ready" or not integer(now+ttl):return None
            needs=json.loads(row["needs"])
            for unit,count in needs.items():
                if db.execute("SELECT capacity-held-spent FROM accounts WHERE unit=?",(unit,)).fetchone()[0]<count:return None
            for unit,count in needs.items():
                db.execute("UPDATE accounts SET held=held+? WHERE unit=?",(count,unit))
                db.execute("INSERT INTO reservations VALUES(?,?,?)",(step,unit,count))
            db.execute("UPDATE steps SET worker=?,fence=fence+1,lease_to=? WHERE id=?",(worker,now+ttl,step))
            self._transition(db,step,"running","reserved",now)
            return row["fence"]+1

    def pause(self,step,revision,question,expires):
        if not integer(revision) or not integer(expires) or not text(question):return False
        with self._tx() as (db,now):
            row=self._step(db,step)
            if not row or (row["state"],row["revision"])!=("ready",revision) or expires<=now:return False
            db.execute("UPDATE steps SET question=?,question_until=? WHERE id=?",(question,expires,step))
            self._transition(db,step,"blocked","waiting for human answer",now)
            return True

    def answer(self,step,revision,prompt_ref,question,actor):
        if not integer(revision) or not all(text(k) for k in (prompt_ref,question,actor)):return False
        with self._tx() as (db,now):
            row=self._step(db,step)
            if (not row or (row["state"],row["revision"],row["prompt_ref"],row["question"],row["actor"])!=
                    ("blocked",revision,prompt_ref,question,actor) or now>=row["question_until"]):return False
            db.execute("UPDATE steps SET question=NULL,question_until=NULL WHERE id=?",(step,))
            self._transition(db,step,"ready","human response bound to the original prompt",now)
            return True

    def start_effect(self,step,worker,fence,intent):
        if not integer(fence) or not text(worker) or not text(intent):return False
        with self._tx() as (db,now):
            row=self._step(db,step)
            if (not row or (row["state"],row["worker"],row["fence"])!=("running",worker,fence)
                    or now>=row["lease_to"] or db.execute("SELECT 1 FROM steps WHERE intent=?",(intent,)).fetchone()):return False
            db.execute("UPDATE steps SET intent=? WHERE id=?",(intent,step))
            self._transition(db,step,"reconciling","intent durable before delivery",now)
            return True

    @staticmethod
    def _release(db,step,consumed):
        for unit,count in db.execute("SELECT unit,amount FROM reservations WHERE step=?",(step,)).fetchall():
            db.execute("UPDATE accounts SET held=held-?,spent=spent+? WHERE unit=?",(count,count if consumed else 0,unit))
        db.execute("DELETE FROM reservations WHERE step=?",(step,))
        db.execute("UPDATE steps SET lease_to=NULL WHERE id=?",(step,))

    def cancel_or_expire(self,step,*,cancel=False):
        if type(cancel) is not bool:return False
        with self._tx() as (db,now):
            row=self._step(db,step)
            if not row or row["state"] in ("completed","cancelled","failed"):return False
            if not cancel and (row["lease_to"] is None or row["lease_to"]>now):return False
            if cancel:
                db.execute("INSERT OR IGNORE INTO cancel_requests VALUES(?,?,?,?)",(step,row["revision"],row["state"],now))
                db.execute("UPDATE steps SET cancel=1 WHERE id=?",(step,))
            if row["state"]=="reconciling":return "reconciling"
            self._release(db,step,False)
            state="cancelled" if cancel else "blocked"
            self._transition(db,step,state,"cancelled" if cancel else "lease expired",now)
            return state

    def reconcile(self,step):
        with self._tx() as (db,now):
            row=self._step(db,step)
            if not row:return None
            if row["state"]!="reconciling":return row["state"]
            try:
                with closing(sqlite3.connect(self.source.as_uri()+"?mode=ro",uri=True,timeout=2)) as witness:
                    matches=witness.execute("SELECT step,fence FROM effects WHERE intent=?",(row["intent"],)).fetchall()
            except sqlite3.Error:
                return "reconciling"
            if matches!=[(step,row["fence"])] or type(matches[0][1]) is not int:return "reconciling"
            self._release(db,step,True)
            self._transition(db,step,"validating","source matched intent, step and fence",now)
            self._transition(db,step,"completed","verified source receipt",now)
            return "completed"

    def inspect(self):
        with self._tx() as (db,now):
            usage=[dict(r) for r in db.execute("SELECT unit,capacity,held,spent FROM accounts ORDER BY unit")]
            reservations=[dict(r) for r in db.execute("SELECT step,unit,amount FROM reservations ORDER BY step,unit")]
            states=[dict(r) for r in db.execute("SELECT s.id,s.state,s.revision,s.fence,s.lease_to,s.intent,s.cancel,"
                        "max(0,?-e.at) AS checkpoint_age FROM steps s JOIN events e ON e.step=s.id AND e.revision=s.revision ORDER BY s.id",(now,))]
            return dict(at=now,accounts=usage,reservations=reservations,steps=states,
                        queued=sum(r["state"]=="ready" for r in states),
                        overdue=[r["id"] for r in states if r["lease_to"] is not None and r["lease_to"]<=now])
