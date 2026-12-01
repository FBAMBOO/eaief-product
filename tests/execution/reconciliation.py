"""Observe native PostgreSQL and the independent SQLite recovery journal through transport cuts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"), str(ROOT/"tests/execution")]
from broker_fixture import execution_fixture
from eaief.reconciliation import Reconciler


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(label,observed,expected):
        checks.append(dict(label=label,observed=observed,expected=expected,passed=observed==expected))
        if observed!=expected:raise AssertionError(checks[-1])
    def rejected(operation):
        try:operation()
        except (ValueError,PermissionError):return True
        return False
    with execution_fixture(inputs,pg,out) as f:
        broker=f["client"](); recovery=Reconciler(broker);tenant="site_east"
        def fixture(key):
            f["register"](key);q=f["request"](key);v=f["validated"](q);return q,v,f["approve"](q,v)
        def reopened():return Reconciler(f["client"]())
        def inspect(q):
            with f["witness"]() as db:
                effects=db.execute("SELECT count(*) FROM eaief_exec.receipts WHERE tenant=%s AND intent=%s",
                                  (q["tenant"],q["intent"])).fetchone()[0]
                obj=db.execute("SELECT value,revision FROM eaief_exec.targets WHERE tenant=%s AND id=%s",
                               (q["tenant"],q["target"])).fetchone()
                return [effects,list(obj)]
        def prepare(q):return recovery.prepare(q)
        def dispatch(q,v,p):return recovery.dispatch(q["tenant"],q["intent"],v,p)
        def status(q):return reopened().status(q["tenant"],q["intent"])
        def examine(q):return reopened().reconcile(q["tenant"],q["intent"])
        q,v,p=fixture("before-dispatch")
        check("persist before handing off",prepare(q),"prepared")
        check("actual effect before first external call",inspect(q),[0,[0,1]])
        check("fresh worker proves unsent absence",examine(q),"proved_absent")
        check("retry following native proof of absence",dispatch(q,v,p),"verified")
        check("verified pair read from native quantity and receipts",inspect(q),[1,[7,2]])
        check("same request after restart",reopened().dispatch(tenant,q["intent"],v,p),"verified")
        check("cross tenant cannot read",rejected(lambda:Reconciler(f["client"]("site_west")).status(tenant,q["intent"])),True)
        check("conflicting same-key edit",rejected(lambda:prepare(q|{"value":19})),True)
        check("core durable unknown boundary", [r["state"] for r in status(q)["phases"]],
              ["prepared","proved_absent","in_flight","unknown_effect","verified"])
        original=broker.source.submit
        q2,v2,p2=fixture("commit-disconnect");prepare(q2)
        def lose_ack(q,p):original(q,p);raise OSError("fixture dropped reply after PG commit")
        broker.source.submit=lose_ack
        check("missing reply recovers committed source exactly once",dispatch(q2,v2,p2),"verified")
        check("missing reply source side",inspect(q2),[1,[7,2]])
        b=f["client"]();waiter=Reconciler(b);begun=Event();finish=Event();q3,v3,p3=fixture("outstanding");waiter.prepare(q3)
        def pause_source(q,p):
            begun.set()
            if not finish.wait(30):raise RuntimeError("test callback timed out")
            return original(q,p)
        b.source.submit=pause_source
        with ThreadPoolExecutor(max_workers=2) as pipe:
            future=pipe.submit(waiter.dispatch,tenant,q3["intent"],v3,p3);assert begun.wait(30)
            check("concurrent worker sees genuine uncommitted operation",inspect(q3),[0,[0,1]])
            check("negative readback while an original is live stays unknown",examine(q3),"unknown_effect")
            check("no blind repeat before native commit",reopened().dispatch(tenant,q3["intent"],v3,p3),"unknown_effect")
            check("outstanding case has independent source key and responsible actor", [status(q3)["owner"],status(q3)["target"]],["operator","outstanding"])
            late=Reconciler(f["client"]());late.broker.clock=lambda: time.time()+75
            check("aged ambiguous handing off",late.status(tenant,q3["intent"])["age_seconds"]>=75,True)
            finish.set()
            check("first authentic request eventually observed",future.result(timeout=20),"verified")
        check("one source receipt after outstanding retry",inspect(q3),[1,[7,2]])
        q4,v4,p4=fixture("no-reply-no-effect");prepare(q4)
        def drop(q,p):raise OSError("transport lost before remote receiver")
        broker.source.submit=drop
        check("detached after handoff, no source receipt",dispatch(q4,v4,p4),"unknown_effect")
        check("request remains unknown after restart despite zero effects",examine(q4),"unknown_effect")
        check("repeated submit cannot introduce effect",reopened().dispatch(tenant,q4["intent"],v4,p4),"unknown_effect")
        check("no effects from that unacknowledged item",inspect(q4),[0,[0,1]])
        q5,v5,p5=fixture("mismatch");prepare(q5)
        def mismatch(q,p):
            original(q,p)
            f["admin"].execute("UPDATE eaief_exec.targets SET value=value+1 WHERE id=%s",(q["target"],))
            raise OSError("lost reply and different independent value")
        broker.source.submit=mismatch
        check("native receipt and business resource disagree",dispatch(q5,v5,p5),"partial_effect")
        check("native business amount and ledger remain independently visible",inspect(q5),[1,[8,2]])
        check("partial retained with responsibility",status(q5)["owner"],"operator")
        check("repeat on partial does not resubmit",dispatch(q5,v5,p5),"partial_effect")
        f["admin"].execute("UPDATE eaief_exec.targets SET value=7 WHERE id=%s",(q5["target"],))
        check("source rectification now independently read back",examine(q5),"verified")
        broker.source.submit=original
        undo=f["request"](q["target"],"reversal-bad",operation="compensate",value=0,revision=2,compensates=q["intent"])
        uv=f["validated"](undo);bad=f["approve"](undo,uv,tenant="site_west")
        check("separately recorded failed compensation",recovery.compensate(tenant,q["intent"],undo,uv,bad),"compensation_failed")
        check("failed compensation source count",inspect(undo),[0,[7,2]])
        check("failure has a responsible name and original source key",[status(undo)["owner"],status(undo)["compensation_for"]],["operator",q["intent"]])
        check("same invalid key cannot silently retry",dispatch(undo,uv,bad),"compensation_failed")
        undo2=undo|{"intent":"reversal-good"};uv2=f["validated"](undo2);up2=f["approve"](undo2,uv2)
        check("cannot compensate an unrelated case",rejected(lambda:recovery.compensate(tenant,q2["intent"],undo2,uv2,up2)),True)
        check("separate approved corrective intent",recovery.compensate(tenant,q["intent"],undo2,uv2,up2),"verified")
        check("exactly one native compensation and correct original bytes",inspect(undo2),[1,[0,3]])
        check("repeat already verified compensation",reopened().compensate(tenant,q["intent"],undo2,uv2,up2),"verified")
        check("old original remains a historical verified receipt",status(q)["state"],"verified")
        q6,v6,p6=fixture("witness-offline");prepare(q6)
        f["admin"].execute("REVOKE SELECT ON eaief_exec.receipts FROM m11_observe")
        check("observer temporarily read-denied",examine(q6),"unknown_effect")
        f["admin"].execute("GRANT SELECT ON eaief_exec.receipts TO m11_observe")
        check("known no handoff recovered from restored observer",examine(q6),"proved_absent")
        with f["witness"]() as w:
            effects=w.execute("SELECT tenant,intent,id,operation,request_sha256,before_value,after_value,revision,compensates FROM eaief_exec.receipts ORDER BY 1,2").fetchall()
        check("physical unique source operations",len(effects),5)
        check("physical unique operation keys",len({(r[0],r[1]) for r in effects}),len(effects))
        with closing(sqlite3.connect(broker.path.as_uri()+"?mode=ro",uri=True)) as d:
            jobs=d.execute("SELECT intent,state FROM jobs ORDER BY intent").fetchall()
            cases=d.execute("SELECT intent,state,owner FROM recovery_cases ORDER BY intent").fetchall()
            diff=[(r[0],r[1]) for r in cases if r[1] in ("unknown_effect","partial_effect","compensation_failed","proved_absent")]
            check("unresolved liabilities stay explicitly named",len(diff),3)
        (out/"source-readback.json").write_text(json.dumps(effects,indent=2),encoding="utf8")
        (out/"core-readback.json").write_text(json.dumps({"jobs":jobs,"cases":cases},indent=2),encoding="utf8")
    (out/"checks.json").write_text(json.dumps(checks,indent=2),encoding="utf8")
    node="W09-T02";dp=ROOT/"evidence/admission/project-development/dispatch";h=json.loads((dp/"current.json").read_bytes())
    card=next(n for n in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if n["id"]==node)
    reg=json.loads((dp/h["registry"]["path"]).read_bytes())["records"]
    components=["src/eaief/reconciliation/__init__.py","src/eaief/execution/__init__.py","src/eaief/execution/source.sql",
                "tests/execution/broker_fixture.py","tests/execution/reconciliation.py"]
    sha=lambda p:sha256(p.read_bytes()).hexdigest()
    m=dict(node_id=node,producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),assertions=len(checks),
           components={n:sha(ROOT/n) for n in components},inputs={n:sha(inputs/n) for n in card["detail"]["inputs"]},
           upstream={k:reg[k]["subject_sha256"] for k in card["deps"]},
           raw={f.relative_to(out).as_posix():sha(f) for f in out.rglob("*") if f.is_file()},
           scope="Isolated conditional PostgreSQL plus SQLite durable source reconciliation. Only set_quantity and separately approved compensations under the authenticated local source executor.")
    (out/"manifest.json").write_text(json.dumps(m,indent=2)+"\n",encoding="utf8")
    print(len(checks),sha(out/"manifest.json"))


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
