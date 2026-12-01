"""Check conditional source effects and truthful state transitions using independent database readback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
import time
import psycopg

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(Path(__file__).parent)]
from broker_fixture import execution_fixture
from eaief.execution import pin

def run(inputs,pg,out):
    checks=[]
    def check(name,observed,expected):
        checks.append(dict(case=name,observed=observed,expected=expected,passed=observed==expected))
        if observed!=expected:raise AssertionError(checks[-1])
    def denied(f):
        try:f()
        except (ValueError,PermissionError):return True
        return False
    with execution_fixture(inputs,pg,out) as f:
        admin=f["admin"];broker=f["client"]()
        def witness(q):
            with f["witness"]() as db:
                return list(db.execute("SELECT value,revision FROM eaief_exec.targets WHERE tenant=%s AND id=%s",
                               (q["tenant"],q["target"])).fetchone()),db.execute("SELECT count(*) FROM eaief_exec.receipts WHERE tenant=%s AND intent=%s",
                               (q["tenant"],q["intent"])).fetchone()[0]
        def setup(name,**change):
            f["register"](name);q=f["request"](name,**change);ref=f["validated"](q);return q,ref,f["approve"](q,ref)
        q,ref,proof=setup("first")
        check("nominal current typed M09 source",f["val"]["validator"].reopen(ref)["validation"]["subject_ref"]["id"],pin(q))
        check("readback connection physical role",f["client"]().source.identity(q["tenant"]),"operator")
        with f["witness"]() as obs:
            check("read-only witness session",obs.execute("SHOW transaction_read_only").fetchone()[0],"on")
            try:obs.execute("UPDATE eaief_exec.targets SET value=0")
            except psycopg.Error:readonly=True
            else:readonly=False
        check("independent witness is unable to submit",readonly,True)
        check("new status empty",broker.status("site_east","first"),None)
        check("submit transport receipt",broker.submit(q,ref,proof),"accepted")
        check("HTTP receipt does not imply verification",broker.status("site_east","first")["state"],"accepted")
        check("source effect",witness(q),([7,2],1))
        check("independent readback",broker.readback("site_east","first")["state"],"verified")
        check("split effect phases",[r["phase"] for r in broker.status("site_east","first")["history"]],["intent_recorded","in_flight","accepted","completed","verified"])
        check("restart preserves receipt",f["client"]().submit(q,ref,proof),"verified")
        check("cross-principal read refused",denied(lambda:f["client"](actor="other-actor").status("site_east","first")),True)
        check("cross-tenant read refused",denied(lambda:broker.status("site_west","first")),True)
        check("changed approval target cannot use old validation",denied(lambda:broker.submit(q|{"value":3},ref,proof)),True)
        for name,modify in (("expired",lambda q,v,p:f["approve"](q,v,changes={"until":int(time.time())-1})),
                  ("wrong-signer",lambda q,v,p:f["approve"](q,v,tenant="site_west")),
                  ("self-approval",lambda q,v,p:f["approve"](q,v,changes={"signer":"operator"})),
                  ("bad-signature",lambda q,v,p:p|{"signature":"00"*64})):
            req,v,p=setup(name)
            check(name,broker.submit(req,v,modify(req,v,p)),"denied")
            check(name+" zero source effect",witness(req),([0,1],0))
        for name,change in (("stale-fence",{"fence":2}),("stale-state",{"revision":2}),("stale-policy",{"epoch":2}),
                            ("alternate-plan",{"plan_sha256":"1"*64})):
            req,v,p=setup(name,**change)
            check(name,broker.submit(req,v,p),"denied");check(name+" zero source effect",witness(req),([0,1],0))
        req,v,p=setup("withdrawn")
        admin.execute("INSERT INTO eaief_exec.withdrawals VALUES(%s,%s,%s)",(req["tenant"],req["target"],pin(p["body"])))
        check("withdrawn exact grant",broker.submit(req,v,p),"denied")
        check("withdrawn remains no effect",witness(req),([0,1],0))
        req,v,p=setup("once")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=[future.result() for future in [pool.submit(client.submit,req,v,p) for client in [f["client"](),f["client"]()]]]
        check("simultaneous same key outcomes",all(s in ("accepted","in_flight") for s in results),True)
        check("one source effect after duplicate",witness(req),([7,2],1))
        check("concurrent native source repeat",broker.source.submit(req,p),"previous")
        undo=f["request"]("first","undo",operation="compensate",revision=2,value=0,compensates="first")
        vr=f["validated"](undo);valid=f["approve"](undo,vr)
        check("original approval does not authorize reversal",denied(lambda:broker.compensate(undo,vr,proof)),True)
        check("unapproved compensation zero",witness(undo),([7,2],0))
        check("new independent reversal",broker.compensate(undo,vr,valid),"accepted")
        check("source actually reversed",witness(undo),([0,3],1))
        check("independently verified reversal",broker.readback("site_east","undo")["state"],"verified")
        admin.execute("UPDATE eaief_exec.targets SET executor='other-actor' WHERE id='first'")
        check("revoked target limits status",denied(lambda:broker.status("site_east","first")),True)
        check("revoked target limits repeat submission",denied(lambda:broker.submit(q,ref,proof)),True)
        with f["witness"]() as db:
            native={table:db.execute("SELECT * FROM eaief_exec."+table+" ORDER BY 1,2").fetchall() for table in ("receipts",)}
            target=db.execute("SELECT tenant,id,value,revision,epoch,fence,executor,enabled FROM eaief_exec.targets ORDER BY 1,2").fetchall()
            native["targets"]=target
        with closing(sqlite3.connect((out/"journal.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
            check("three independently reported lasting operations",db.execute("SELECT count(*) FROM jobs WHERE state in ('accepted','verified')").fetchone()[0],3)
    (out/"checks.json").write_text(json.dumps(checks,indent=2)+"\n",encoding="utf8")
    (out/"source-readback.json").write_text(json.dumps(native,indent=2)+"\n",encoding="utf8")
    node="W09-T01";d=ROOT/"evidence/admission/project-development/dispatch";h=json.loads((d/"current.json").read_bytes())
    cfg=json.loads((inputs/"plan/dispatch/dag.json").read_bytes());c=next(n for n in cfg["nodes"] if n["id"]==node)
    registry=json.loads((d/h["registry"]["path"]).read_bytes())["records"]
    source=["src/eaief/execution/__init__.py","src/eaief/execution/source.sql","tests/execution/broker_fixture.py","tests/execution/broker.py"]
    sha=lambda f:sha256(f.read_bytes()).hexdigest()
    manifest=dict(node_id=node,producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),assertions=len(checks),
           components={n:sha(ROOT/n) for n in source},inputs={n:sha(inputs/n) for n in c["detail"]["inputs"]},
           upstream={k:registry[k]["subject_sha256"] for k in c["deps"]},raw={f.name:sha(f) for f in out.iterdir() if f.is_file()},
           scope="An isolated PG conditional set-quantity and separately approved compensating operation; authenticated actor, signed scoped approval, current M09, physical read-only PG observer and transactional SQLite intent journal.")
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf8")
    print(len(checks),sha(out/"manifest.json"))
if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))

