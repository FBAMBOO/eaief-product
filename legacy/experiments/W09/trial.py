"""Replay constrained business actions against an isolated signed PostgreSQL source and independent Core journal."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys


def run(inputs, pg, out):
    root=Path(__file__).resolve().parents[2]
    sys.path.insert(0,str(inputs/"E1/labs/service/code"))
    from pg_local import isolated_pg
    from p09 import Source, digest
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    results={"T01":[],"T02":[]}
    dirs={n:out/("X-SCOPE-W09-"+n)/"attempt-003" for n in results}
    for d in dirs.values():d.mkdir(parents=True,exist_ok=False)
    dbpath=dirs["T02"]/"core.sqlite"
    with closing(sqlite3.connect(dbpath)) as core,core:
        core.executescript("create table job(intent primary key, binding, actor, source_key, created, state);"
                           "create table audit(seq integer primary key,intent,phase,clock);")
    def check(node,case,received,expected):
        results[node].append(dict(case=case,actual=received,expected=expected,passed=received==expected))
        if received!=expected:raise AssertionError((case,received,expected))
    with isolated_pg(pg) as connect,connect() as ctrl:
        ticks=[100]
        src=Source(connect,lambda:ticks[0])
        def req(name,intent=None):
            return dict(id=name,intent=intent or name,tenant="SIM-A",actor="SIM-executor",env="SIM",
                        epoch=1,fence=1,revision=1,value=5,action="set_quantity",purpose="simulation",unit="item")
        def register(name):
            ctrl.execute("insert into orders values(%s,0,1,1,1)",(name,))
        def witness(q):
            with connect() as read:
                return dict(source=list(read.execute("select value,revision,epoch,fence from orders where id=%s",(q["id"],)).fetchone()),
                            receipt_count=read.execute("select count(*) from receipt where intent=%s",(q["intent"],)).fetchone()[0])
        def snapshot(q):
            with closing(sqlite3.connect(dbpath)) as core:
                row=core.execute("select state,source_key,actor,created from job where intent=?",(q["intent"],)).fetchone()
                return dict(state=row[0],source_key=row[1],owner=row[2],age=ticks[0]-row[3])
        def update(q,state):
            with closing(sqlite3.connect(dbpath)) as core,core:
                core.execute("update job set state=? where intent=?",(state,q["intent"]))
                core.execute("insert into audit(intent,phase,clock) values(?,?,?)",(q["intent"],state,ticks[0]))
            return state
        def submit(q,token,outage=None):
            with closing(sqlite3.connect(dbpath)) as core,core:
                core.execute("begin immediate")
                old=core.execute("select binding,state from job where intent=?",(q["intent"],)).fetchone()
                if old:
                    if old[0]!=digest(q):return "conflict"
                    if old[1]!="proved_absent":return old[1]
                    core.execute("update job set state='submitting' where intent=?",(q["intent"],))
                else:core.execute("insert into job values(?,?,?,?,?,'submitting')",(q["intent"],digest(q),"sim-reconciler",q["id"],ticks[0]))
                core.execute("insert into audit(intent,phase,clock) values(?,?,?)",(q["intent"],"durable-intent",ticks[0]))
            if outage=="before":return update(q,"unknown_effect")
            verdict=src.submit(q,token)
            if outage=="after":return update(q,"unknown_effect")
            if verdict in ("accepted","previous"):
                return update(q,"accepted")
            return update(q,"manual_reconcile" if q["action"]=="compensate" else "denied")
        def reconcile(q,available=True):
            # A positive readback must bind the actual source record, revision and original request.
            with closing(sqlite3.connect(dbpath)) as journal:
                binding=journal.execute("select binding from job where intent=?",(q["intent"],)).fetchone()
                if binding!=(digest(q),):
                    return "conflict"
            status=src.readback(q,available)
            if status=="verified":return update(q,"verified")
            if not available:return update(q,"unknown_effect")
            observed=witness(q)
            if not observed["receipt_count"] and observed["source"][1:]==[q["revision"],q["epoch"],q["fence"]]:
                return update(q,"proved_absent")
            return update(q,"manual_reconcile")
        register("parallel")
        q=req("parallel");token=src.approve(q,"SIM-reviewer",150)
        with ThreadPoolExecutor(6) as pool:
            multiple=list(pool.map(lambda _:src.submit(q,token),range(16)))
        check("T01","16-competing-submissions",[multiple.count("accepted"),multiple.count("previous"),witness(q)["receipt_count"]],[1,15,1])
        for case,change,reason in [("absent",{},None),("expired",{},90),("wrong-fence",{"fence":2},150),("stale-revision",{"revision":2},150),
                                   ("different-source",{"tenant":"SIM-B"},150),("boolean-source-revision",{"revision":True},150)]:
            register(case);p={**req(case),**change};allow=src.approve(p,"SIM-reviewer",reason) if reason else None
            check("T01",case,[src.submit(p,allow),witness(p)["receipt_count"]],["denied",0])
        register("admit");p=req("admit");allow=src.approve(p,"SIM-reviewer",150)
        check("T01","transport-accepted-only",submit(p,allow),"accepted")
        check("T01","separate-source-readback",reconcile(p),"verified")
        check("T01","bound-reconciliation",[reconcile({**p,"value":8}),snapshot(p)["state"]],["conflict","verified"])
        for label,cut,source_count,next_state in [("cut-prior","before",0,"proved_absent"),("lost-reply","after",1,"verified")]:
            register(label);p=req(label);allow=src.approve(p,"SIM-reviewer",150)
            check("T02",label+"/unknown",submit(p,allow,cut),"unknown_effect")
            ticks[0]+=1
            state=snapshot(p)
            check("T02",label+"/responsible",[state["owner"],state["source_key"],state["age"]],["sim-reconciler",label,1])
            check("T02",label+"/retry-before-reconcile",[submit(p,allow),witness(p)["receipt_count"]],["unknown_effect",source_count])
            check("T02",label+"/restore-readback",reconcile(p),next_state)
            if next_state=="proved_absent":
                check("T02",label+"/after-proved-absent",[submit(p,allow),reconcile(p),witness(p)["receipt_count"]],["accepted","verified",1])
        register("partial-order");p=req("partial-order");allow=src.approve(p,"SIM-reviewer",150)
        submit(p,allow,"after")
        check("T02","unavailable-read",reconcile(p,False),"unknown_effect")
        ctrl.execute("update orders set value=7,revision=3 where id='partial-order'")
        check("T02","partial-effect-and-witness",reconcile(p),"manual_reconcile")
        check("T02","manual-owner",snapshot(p)["owner"],"sim-reconciler")
        before=witness(p)
        compensation={**p,"intent":"compensate-bad","action":"compensate","value":0,"revision":3,"compensates":p["intent"]}
        check("T02","changed-source-compensation",[submit(compensation,src.approve(compensation,"SIM-reviewer",150)),witness(compensation)["receipt_count"]],["manual_reconcile",0])
        check("T02","unresolved-compensation-owner",snapshot(compensation)["owner"],"sim-reconciler")
        check("T02","manual-action-does-not-alter-source",witness(p),before)
        original=req("lost-reply")
        c={**original,"intent":"compensate-ok","action":"compensate","value":0,"revision":2,"compensates":original["intent"]}
        check("T02","old-approval-not-reusable",src.submit(c,src.approve(original,"SIM-reviewer",150)),"denied")
        approval=src.approve(c,"SIM-reviewer",150)
        check("T02","distinct-approved-compensation",[submit(c,approval,"after"),reconcile(c),witness(c)],["unknown_effect","verified",dict(source=[0,3,1,1],receipt_count=1)])
        check("T02","no-repeat-compensation",submit(c,approval),"verified")
        with connect() as read:
            snaps={name:read.execute("select * from "+name+" order by 1").fetchall() for name in ("orders","receipt")}
    for n,rows in results.items():
        dest=dirs[n]
        (dest/"observations.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows),encoding="utf8")
        (dest/"source-readback.json").write_text(json.dumps(snaps,indent=2)+"\n",encoding="utf8")
        spec=next(s["detail"] for s in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if s["id"]=="X-SCOPE-W09-"+n)
        files={f.name:sha256(f.read_bytes()).hexdigest() for f in dest.iterdir()}
        obj=dict(node_id="X-SCOPE-W09-"+n,producer_id="Codex /root/platform",scope=spec["operation"],checks=len(rows),
                 sources={"experiments/W09/trial.py":sha256(Path(__file__).read_bytes()).hexdigest()},
                 frozen={k:sha256((inputs/k).read_bytes()).hexdigest() for k in [*spec["inputs"],"E1/labs/service/code/p09.py"]},
                 evidence=files,poc=spec["poc"],alternatives="Source receipt/current row versus command status alone; held and compared the lost-response branch.",
                 limit="Isolated PG16.16 synthetic order/set-quantity and SQLite Core journal. No site, distributed, or managed-source claims.",
                 cost_rollback="Temporary local cluster and journal; no remote resource or release. Local rollback is a new signed compensation.",formal_acceptance=False)
        (dest/"manifest.json").write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        print(n,len(rows))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
