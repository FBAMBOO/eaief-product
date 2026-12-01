"""Reconcile answers and archived citations against separately controlled originals."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from importlib import import_module
import gc
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(Path(__file__).resolve().parent)]
from adapters.source.scoped import Unavailable
from scoped_fixture import scoped_fixture


def encode(data):
    return json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()


def run(card,inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    results=[]
    def check(label,got,want):
        results.append(dict(case=label,actual=got,expected=want,passed=got==want))
        if got!=want:raise AssertionError(results[-1])
    def denied(label,fn):
        try:fn()
        except Unavailable:check(label,"withheld","withheld")
        else:check(label,"returned","withheld")
    with TemporaryDirectory() as scratch:
        root=Path(scratch)
        database=root/"source.db"
        def sql(statement,args=()):
            with closing(sqlite3.connect(database)) as db,db:
                return db.execute(statement,args).fetchall()
        sql("CREATE TABLE native_record(tenant,object_id,revision INTEGER,principal,body BLOB)")
        key="fixture"
        tenant="site_east"
        policy={"record_store":database.name}
        if card=="S14":
            scope="registered-area"
            policy["scope"]=scope
            base=dict(ticket=key,scope=scope)
            sql("CREATE TABLE expert_ticket(tenant,ticket,scope,revision INTEGER,state)")
            sql("CREATE TABLE expert_role(tenant,principal,scope,role,expires INTEGER)")
            sql("CREATE TABLE expert_answer(tenant,ticket,revision INTEGER,scope,principal,claim,expires INTEGER,approved INTEGER)")
            sql("INSERT INTO expert_ticket VALUES(?,?,?,1,'confirmed')",(tenant,key,scope))
            expires=int(time())+3600
            for person in ("operator-J","operator-K"):
                sql("INSERT INTO expert_role VALUES(?,?,?,'approved-expert',?)",(tenant,person,scope,expires))
                sql("INSERT INTO expert_answer VALUES(?,?,1,?,?,?, ?,1)",(tenant,key,scope,person,"second shift",expires))
        else:
            policy.update(hosts=["docs.fixture.invalid"],outbound=False,version=3,license="internal-citation")
            publication=dict(url="https://docs.fixture.invalid/manual",version=3,published="2026-11-25",
                             license="internal-citation",sections={"remaining":"read the archived source first"})
            capture=root/"manual.json"
            capture.write_bytes(encode(publication))
            base={k:v for k,v in publication.items() if k!="sections"}
            base.update(capture=capture.name,capture_sha256=sha256(capture.read_bytes()).hexdigest(),available=True,
                        revision=1,document=key,section="remaining",quotation="archived source")
        with scoped_fixture(inputs,pg,root,card,policy=policy) as (catalog,ledger,grant,_,_):
            port=import_module("adapters.source.class_"+str(int(card[1:]))).open_source(catalog,root)
            def publish(key,rev,body,owner=tenant,acl=("analyst",)):
                raw=encode(body)
                sql("INSERT INTO native_record VALUES(?,?,?,?,?)",(owner,key,rev,"analyst",raw))
                ledger.event(owner,key,rev,dict(native_sha256=sha256(raw).hexdigest()),acl=acl)
            publish(key,1,base);publish("foreign",1,base,"site_west");publish("hidden",1,base,acl=("other",))
            get=lambda:port.call("read",key)
            first=get()
            if card=="S14":
                check("original agreement",first,dict(ticket=key,claim="second shift",scope=scope,principals=["operator-J","operator-K"],expires=expires))
                mutations=[("UPDATE expert_ticket SET state='reopened'","UPDATE expert_ticket SET state='confirmed'"),
                           ("UPDATE expert_ticket SET revision=2","UPDATE expert_ticket SET revision=1"),
                           ("UPDATE expert_role SET role='other'","UPDATE expert_role SET role='approved-expert'"),
                           ("UPDATE expert_answer SET approved=0","UPDATE expert_answer SET approved=1"),
                           ("UPDATE expert_answer SET expires=0",f"UPDATE expert_answer SET expires={expires}"),
                           ("UPDATE expert_role SET expires=0",f"UPDATE expert_role SET expires={expires}"),
                           ("UPDATE expert_answer SET claim='third shift' WHERE principal='operator-K'","UPDATE expert_answer SET claim='second shift'"),
                           ("UPDATE expert_ticket SET tenant='site_west'","UPDATE expert_ticket SET tenant='site_east'")]
                for change,restore in mutations:
                    sql(change);denied(change,get);sql(restore);check("restored "+change,get(),first)
            else:
                check("archived citation exact",first["quotation"],"archived source")
                check("independent capture hash",first["capture_sha256"],sha256(capture.read_bytes()).hexdigest())
                capture.write_bytes(b"unavailable")
                denied("changed archival bytes",get);capture.write_bytes(encode(publication))
                for i,delta in enumerate((dict(url="http://docs.fixture.invalid/manual"),dict(url="https://outside.invalid/manual"),
                    dict(license="unknown"),dict(available=False),dict(version=True),dict(quotation="different text"),
                    dict(section="elsewhere"),dict(published="2026-02-30"),dict(capture="../outside"),
                    dict(capture_sha256="0"*64)),2):
                    name="negative-"+str(i)
                    publish(name,1,dict(base,document=name,**delta))
                    denied(str(delta),lambda:port.call("fetch",name))
                grant(2,policy=dict(policy,outbound=True));denied("outbound disabled",get)
                grant(3)
            check("unique authorized discovery",port.call("discover"),[key])
            check("authorized snapshot",port.call("snapshot"),{key:first})
            check("search",port.call("search",needle=first.get("claim",first.get("quotation"))),{key:first})
            check("independent feed filter",[r["key"] for r in port.call("changes")],[key])
            denied("cannot administer",lambda:port.call("revoke"))
            denied("different tenant",lambda:port.call("read","foreign"))
            denied("different ACL",lambda:port.call("read","hidden"))
            operations=("describe","probe","capabilities","health","discover","snapshot","fetch","verify_acl","search","changes","tombstones")
            grant(4,False)
            for op in operations:denied("withdrew "+op,lambda:port.call(op,key))
            grant(5)
            for op in operations:check("restored "+op,port.call(op,key) is not None,True)
            ledger.event(tenant,key,2,{},op="delete",acl=["analyst"])
            check("observable deletion",[r["revision"] for r in port.call("tombstones")],[2])
            denied("retired content",get)
            check("close",port.call("close"),"closed")
            denied("closed port",get)
            original_records=sql("SELECT tenant,object_id,revision,principal,hex(body) FROM native_record")
        gc.collect()
    (out/"checks.jsonl").write_bytes(b"".join(encode(r)+b"\n" for r in results))
    (out/"source.json").write_bytes(encode(dict(native_rows=original_records,policy=policy)))
    node="W04-"+card;d=ROOT/"evidence/admission/project-development/dispatch"
    p=json.loads((d/"current.json").read_bytes())
    rows=json.loads((d/p["registry"]["path"]).read_bytes())["records"]
    task=next(n for n in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if n["id"]==node)
    h=lambda path:sha256(path.read_bytes()).hexdigest()
    components=["adapters/source/_source_port.py","adapters/source/scoped.py","adapters/source/native_records.py",
                "tests/sources/scoped_fixture.py","tests/sources/expert_publication.py",f"adapters/source/class_{card[1:]}/__init__.py"]
    m=dict(node_id=node,producer_id="Codex /root",contributors=["Codex /root/baselines"],prepared_at=datetime.now(timezone.utc).isoformat(),
           checks=len(results),sources={k:h(ROOT/k) for k in components},inputs={k:h(inputs/k) for k in task["detail"]["inputs"]},
           upstream={k:rows[k]["subject_sha256"] for k in task["deps"]},evidence={p.name:h(p) for p in out.iterdir()},
           limits="Isolated synthetic expert authority and locally archived licensed fixture only")
    (out/"manifest.json").write_bytes(json.dumps(m,ensure_ascii=False,indent=2).encode()+b"\n")
    print(node,len(results),h(out/"manifest.json"))


if __name__=="__main__":
    run(sys.argv[1],*(Path(arg).resolve() for arg in sys.argv[2:]))
