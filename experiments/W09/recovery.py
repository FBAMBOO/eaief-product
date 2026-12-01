"""A source readback can prove a submitted effect, while an empty snapshot cannot disprove an in-flight one."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
from threading import Event


class Journal:
    def __init__(self,state,source,connection,clock,digest):
        self.state,self.source,self.connection,self.clock,self.digest=state,source,connection,clock,digest
        with closing(sqlite3.connect(state)) as db,db:
            db.executescript("create table job(intent primary key,binding,resource,owner,created,state,version integer); "
                             "create table audit(seq integer primary key,intent,phase,clock);")

    def status(self,intent):
        with closing(sqlite3.connect(self.state)) as db:
            return db.execute("select binding,state,version,resource,owner,created from job where intent=?",(intent,)).fetchone()

    def advance(self,q,version,state):
        with closing(sqlite3.connect(self.state)) as db,db:
            changed=db.execute("update job set state=?,version=version+1 where intent=? and version=?",
                               (state,q["intent"],version)).rowcount
            if changed:
                db.execute("insert into audit(intent,phase,clock) values(?,?,?)",(q["intent"],state,self.clock()))
            return db.execute("select state from job where intent=?",(q["intent"],)).fetchone()[0]

    def submit(self,q,approval,cut=None,before_effect=None):
        with closing(sqlite3.connect(self.state)) as db,db:
            db.execute("begin immediate")
            record=db.execute("select binding,state,version from job where intent=?",(q["intent"],)).fetchone()
            phase="not_sent" if cut=="before" else "in_flight"
            if record:
                if record[0]!=self.digest(q):return "conflict"
                if record[1]!="proved_absent":return record[1]
                version=record[2]+1
                db.execute("update job set state=?,version=? where intent=?",(phase,version,q["intent"]))
            else:
                version=1
                db.execute("insert into job values(?,?,?,'sim-reconciler',?,?,?)",
                           (q["intent"],self.digest(q),q["id"],self.clock(),phase,version))
            db.execute("insert into audit(intent,phase,clock) values(?,?,?)",(q["intent"],phase,self.clock()))
        if cut=="before":return "not_sent"
        reply=self.source.submit(q,approval,after_preflight=before_effect)
        if cut=="after":result="unknown_effect"
        elif reply in {"accepted","previous"}:result="accepted"
        else:result="manual_reconcile" if q["action"]=="compensate" else "denied"
        return self.advance(q,version,result)

    def reconcile(self,q,available=True):
        receipt=self.status(q["intent"])
        if not receipt or receipt[0]!=self.digest(q):return "conflict"
        stage,version=receipt[1:3]
        if stage=="verified":return stage
        if not available:return "unknown_effect"
        with self.connection() as db,db.transaction():
            # One consistent snapshot binds audit and current source rows; missing rows stay unresolved.
            db.execute("set transaction isolation level repeatable read, read only")
            proof=db.execute("select binding,result,source_revision from receipt where intent=%s",(q["intent"],)).fetchone()
            row=db.execute("select value,revision,epoch,fence from orders where id=%s",(q["id"],)).fetchone()
        if proof and row and proof==(self.digest(q),row[0],row[1]) and row[:2]==(q["value"],q["revision"]+1):
            next_state="verified"
        elif not row or proof:
            next_state="manual_reconcile"
        elif stage in ("not_sent","proved_absent") and row[1:]==(q["revision"],q["epoch"],q["fence"]):
            next_state="proved_absent"
        else:
            # After transport handoff an absent receipt may race a running source transaction.
            # Leave the generation intact so the active submitter can finish recording its result.
            return "unknown_effect" if stage in ("in_flight","unknown_effect","accepted") else stage
        return self.advance(q,version,next_state)


def main(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(inputs/"E1/labs/service/code"))
    from pg_local import isolated_pg
    from p09 import Source, digest
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    rows=[]
    def check(name,actual,expected):
        rows.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:raise AssertionError(name)
    with isolated_pg(pg) as connect,connect() as admin:
        clock=[100];source=Source(connect,lambda:clock[0])
        ledger=Journal(out/"core.sqlite",source,connect,lambda:clock[0],digest)
        def req(name):
            admin.execute("insert into orders values(%s,0,1,1,1)",(name,))
            return dict(id=name,intent=name,actor="SIM-executor",tenant="SIM-A",env="SIM",action="set_quantity",
                        purpose="simulation",unit="item",revision=1,epoch=1,fence=1,value=5)
        def grant(q):return source.approve(q,"SIM-reviewer",150)
        def effects(q):
            with connect() as db:return db.execute("select count(*) from receipt where intent=%s",(q["intent"],)).fetchone()[0]
        early=req("before")
        check("lost-before-handoff",ledger.submit(early,grant(early),cut="before"),"not_sent")
        check("repeat-without-readback",ledger.submit(early,grant(early)),"not_sent")
        check("authoritative-absence-before-handoff",ledger.reconcile(early),"proved_absent")
        check("authorized-retry",[ledger.submit(early,grant(early)),ledger.reconcile(early),effects(early)],["accepted","verified",1])
        lost=req("after")
        check("lost-after-handoff",ledger.submit(lost,grant(lost),cut="after"),"unknown_effect")
        clock[0]+=3
        st=ledger.status(lost["intent"])
        check("unknown-owner-age",[st[3],st[4],clock[0]-st[5]],["after","sim-reconciler",3])
        check("no-blind-retry",[ledger.submit(lost,grant(lost)),effects(lost)],["unknown_effect",1])
        check("unavailable-then-confirmed",[ledger.reconcile(lost,False),ledger.reconcile(lost)],["unknown_effect","verified"])
        live=req("live");entered,release=Event(),Event()
        def delay():
            entered.set()
            if not release.wait(5):raise TimeoutError
        with ThreadPoolExecutor(1) as executor:
            task=executor.submit(ledger.submit,live,grant(live),before_effect=delay)
            try:
                assert entered.wait(3)
                check("no-receipt-while-source-running",[ledger.reconcile(live),effects(live)],["unknown_effect",0])
                check("same-key-pending-stays-in-flight",ledger.submit(live,grant(live)),"in_flight")
            finally:release.set()
            check("actual-source-finished",[task.result(),ledger.reconcile(live),effects(live)],["accepted","verified",1])
        mismatch=req("partial");ledger.submit(mismatch,grant(mismatch),cut="after")
        admin.execute("update orders set value=7,revision=3 where id=%s",(mismatch["id"],))
        check("receipt-mismatch",ledger.reconcile(mismatch),"manual_reconcile")
        c={**mismatch,"intent":"bad-c","action":"compensate","value":0,"revision":3,"compensates":mismatch["intent"]}
        check("partial-compensation-manual",[ledger.submit(c,grant(c)),effects(c)],["manual_reconcile",0])
        check("named-assignee",ledger.status(c["intent"])[4],"sim-reconciler")
        missing=req("deleted");ledger.submit(missing,grant(missing),cut="before")
        admin.execute("delete from orders where id=%s",(missing["id"],))
        check("deleted-source",[ledger.reconcile(missing),ledger.status(missing["intent"])[4]],["manual_reconcile","sim-reconciler"])
        c={**lost,"intent":"compensate","action":"compensate","value":0,"revision":2,"compensates":lost["intent"]}
        check("original-approval-cannot-compensate",source.submit(c,grant(lost)),"denied")
        check("independently-authorized-compensation",[ledger.submit(c,grant(c),cut="after"),ledger.reconcile(c),effects(c)],["unknown_effect","verified",1])
        check("compensation-retry-no-duplication",[ledger.submit(c,grant(c)),effects(c)],["verified",1])
        check("reconcile-must-use-original-binding",ledger.reconcile({**c,"value":7}),"conflict")
        with connect() as db:
            source_result={t:db.execute("select * from "+t+" order by 1").fetchall() for t in ("orders","receipt")}
    for filename,data in [("observations.jsonl","".join(json.dumps(r)+"\n" for r in rows)),("source-readback.json",json.dumps(source_result,indent=2))]:
        (out/filename).write_text(data,encoding="utf8")
    spec=next(n["detail"] for n in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if n["id"]=="X-SCOPE-W09-T02")
    subject=dict(node_id="X-SCOPE-W09-T02",producer_id="Codex /root/platform",scope="Isolated PG16.16 signed source and SQLite recovery journal.",checks=len(rows),
                 source={"experiments/W09/recovery.py":sha256(Path(__file__).read_bytes()).hexdigest()},
                 inputs={name:sha256((inputs/name).read_bytes()).hexdigest() for name in [*spec["inputs"],"E1/labs/service/code/p09.py"]},
                 evidence={p.name:sha256(p.read_bytes()).hexdigest() for p in out.iterdir()},
                 scope_limit="No production key domain, distributed tenant, automated blind retry, or external effect. In-flight or unknown absent receipts remain unresolved.",
                 poc=spec["poc"],alternative="Source-side readback versus transport acknowledgement; explicit lost-before/lost-after and in-flight controls.",
                 costs="Temporary local PostgreSQL and SQLite; no external spend. Dispose synthetic stores after measurement.",formal_acceptance=False)
    (out/"manifest.json").write_text(json.dumps(subject,indent=2)+"\n",encoding="utf8");print(len(rows))


if __name__=="__main__":
    main(*(Path(p).resolve() for p in sys.argv[1:]))
