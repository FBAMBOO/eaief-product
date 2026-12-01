"""Exercise the authenticated telemetry and event-stream adapters with separate native observations."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import gc
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/sources")]
from scoped_fixture import scoped_fixture
from adapters.source.class_12 import open_source
from adapters.source.class_13 import EventStream,encode
from adapters.source.scoped import Unavailable


def run(inputs,pg,out,kind):
    node="W04-"+kind
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(case,actual,expected):
        checks.append(dict(case=case,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:
            raise AssertionError(checks[-1])
    def denies(case,fn):
        try:
            fn()
        except Unavailable:
            check(case,"denied","denied")
        else:
            check(case,"allowed","denied")
    if kind=="S12":
        file,table,opener="telemetry.sqlite","trace_revision",open_source
        policy={"sensitivities":["fixture-visible"]}
    elif kind=="S13":
        file,table,opener="stream.sqlite","partition_revision",EventStream
        policy={"topic":"stream-a","partitions":[0],"max_batch":1}
    else:
        raise ValueError(kind)
    with TemporaryDirectory(prefix="eaief-"+kind) as tmp:
        root=Path(tmp).resolve()
        native=root/file
        with closing(sqlite3.connect(native)) as writer,writer:
            writer.execute(f"CREATE TABLE {table}(tenant,source_key,revision INTEGER,body BLOB,PRIMARY KEY(tenant,source_key,revision))")
        with scoped_fixture(inputs,pg,root,kind,policy=policy) as (catalog,ledger,set_grant,admin,observer):
            port=opener(catalog,root)
            def store(key,rev,body,acl=("analyst",),tenant="site_east"):
                raw=encode(body) if not isinstance(body,bytes) else body
                with closing(sqlite3.connect(native)) as writer,writer:
                    writer.execute(f"INSERT INTO {table} VALUES(?,?,?,?)",(tenant,key,rev,raw))
                p={"native_sha256":sha256(raw).hexdigest(),"source_key":"forged","source_revision":99,
                   "source_policy":{"topic":"other","sensitivities":["restricted"]}}
                ledger.event(tenant,key,rev,p,acl=acl)
            if kind=="S12":
                base=dict(sensitivity="fixture-visible",trace="trace-p",offset=8,sampled=False,
                          events=[{"id":"late","event_time":7,"kind":"trace"},{"id":"early","event_time":1,"kind":"log"},
                                  {"id":"gauge","event_time":3,"kind":"metric"}])
            else:
                first={"offset":0,"id":"i0","key":"work","value":"value","delete":False}
                deleted={"offset":1,"id":"i1","key":"work","value":None,"delete":True}
                base={"topic":"stream-a","partition":0,"messages":[deleted,first,first]}
            store("target",1,base)
            store("private",1,base,acl=["other"])
            store("west-key",1,base,tenant="site_west")
            value=port.call("fetch","target")
            check("current source ACL",port.call("verify_acl","target"),True)
            check("permitted discovery",port.call("discover"),["target"])
            check("search projection",port.call("search",needle="trace-p" if kind=="S12" else "stream-a"),{"target":value})
            check("current snapshot",port.call("snapshot"),{"target":value})
            check("visible changes",[r["key"] for r in port.call("change_feed")],["target"])
            denies("different ACL",lambda:port.call("fetch","private"))
            denies("different tenant",lambda:port.call("fetch","west-key"))
            for op in ("describe","capabilities","probe","health"):
                check("live "+op,port.call(op)["epoch"],1)
            denies("cannot revoke through read channel",lambda:port.call("revoke"))
            store("malformed",1,b"broken")
            denies("malformed native record",lambda:port.call("fetch","malformed"))
            if kind=="S12":
                check("time order and stable projection",value["events"],["early","gauge","late"])
                check("physical field times",value["times"],[1,3,7])
                check("typed log metric and trace",value["kinds"],["log","metric","trace"])
                check("receipt is no business effect",value["business_effect"],"unknown")
                for name,delta in (("sampled",{"sampled":True}),("missing",{"events":[]})):
                    store(name,1,{**base,**delta})
                    check("incomplete "+name,port.call("fetch",name)["coverage"],"incomplete")
                for name,delta in (("unknown-sensitivity",{"sensitivity":"restricted"}),("typed-offset",{"offset":True}),
                                   ("sampling-type",{"sampled":"no"}),("disagreed-event",{"events":[{"id":"dup","event_time":1},
                                    {"id":"dup","event_time":2}]})):
                    store(name,1,{**base,**delta})
                    denies(name,lambda:port.call("fetch",name))
            else:
                check("native duplicate collapsed and ordered",[v["offset"] for v in value["messages"]],[0,1])
                first_ack=port.consume("target")
                check("durable pressure limit",[first_ack["committed_ack"],first_ack["objects"]],[0,{"work":"value"}])
                port=opener(catalog,root)
                second=port.consume("target")
                check("resume native tombstone",[second["committed_ack"],second["objects"],second["consumed_ids"]],[1,{},["i0","i1"]])
                check("duplicate replay",port.consume("target")["applied"],0)
                with closing(sqlite3.connect(ledger.path)) as auditor:
                    saved=json.loads(auditor.execute("SELECT state FROM consumer WHERE source_key='target'").fetchone()[0])
                check("independent committed state",[saved["checkpoint"],saved["objects"],list(saved["offsets"])],[1,{},["0","1"]])
                for name,delta in (("wrong-topic",{"topic":"west"}),("partition",{"partition":1}),("bool-partition",{"partition":False}),
                                   ("offset-type",{"messages":[dict(first,offset=True)]}),("duplicate-conflict",{"messages":[first,dict(first,value="other")]}),
                                   ("id-conflict",{"messages":[first,dict(first,value="other",offset=2)]})):
                    store(name,1,{**base,**delta})
                    denies(name,lambda:port.consume(name))
                store("gap",1,{**base,"messages":[deleted]})
                aliased=port.consume("gap")
                check("new source locator retains subscription checkpoint",[aliased["committed_ack"],aliased["applied"]],[1,0])
                store("target",2,{**base,"messages":[dict(first,value="changed"),deleted]})
                denies("prior acknowledged data cannot change",lambda:port.consume("target"))
                with closing(sqlite3.connect(ledger.path)) as auditor:
                    saved2=json.loads(auditor.execute("SELECT state FROM consumer WHERE source_key='target'").fetchone()[0])
                check("rejection leaves checkpoint byte-equivalent",saved2,saved)
            store("untrusted",1,base)
            with closing(sqlite3.connect(native)) as writer,writer:
                writer.execute(f"UPDATE {table} SET body=? WHERE source_key='untrusted'",(b"changed",))
            denies("original source drift",lambda:port.call("fetch","untrusted"))
            ledger.event("site_east","unknown",None,{},acl=["analyst"])
            denies("version unknown",lambda:port.call("fetch","unknown"))
            ledger.event("site_east","target",3,{},"delete",acl=["analyst"])
            deleted_rows=port.call("tombstones")
            check("observable deletion",[(r["key"],r["revision"]) for r in deleted_rows],[("target",3)])
            check("cursor resume",port.call("change_feed",after=deleted_rows[0]["seq"]),[])
            denies("deleted source",lambda:port.call("fetch","target"))
            set_grant(2,False)
            for op in ("describe","capabilities","probe","health","snapshot","discover","fetch","search","change_feed","tombstones","verify_acl"):
                denies("withdrawn "+op,lambda op=op:port.call(op,"target"))
            if kind=="S13":
                denies("withdrawn ack",lambda:port.consume("gap"))
            set_grant(3,True)
            store("target",4,base)
            check("fresh delegation",port.call("fetch","target"),value)
            if kind=="S13":
                check("future event cannot fill new-epoch gap",port.consume("gap")["committed_ack"],-1)
                check("epoch scoped fresh checkpoint",port.consume("target")["committed_ack"],0)
            check("close",port.call("close"),"closed")
            denies("closed fetch",lambda:port.call("fetch","target"))
            if kind=="S13":
                denies("closed ack",lambda:port.consume("target"))
            with closing(sqlite3.connect(ledger.path)) as auditor:
                audit=[list(r) for r in auditor.execute("SELECT seq,tenant,key,revision,op,acl FROM events ORDER BY seq")]
                if kind=="S13":
                    states=[list(r[:-1])+[json.loads(r[-1])] for r in auditor.execute("SELECT * FROM consumer ORDER BY epoch,source_key")]
                    (out/"consumer.json").write_bytes(encode(states))
            with closing(sqlite3.connect(native)) as auditor:
                pins=[[*r[:3],sha256(r[3]).hexdigest()] for r in auditor.execute(f"SELECT * FROM {table} ORDER BY tenant,source_key,revision")]
            (out/"native.json").write_bytes(encode({"feed":audit,"physical_revision_pins":pins}))
        gc.collect()  # Release SQLite statement-cache cycles from upstream SIM provisioning on Windows.
    (out/"checks.jsonl").write_bytes(b"".join(encode(row)+b"\n" for row in checks))
    digest=lambda p:sha256(p.read_bytes()).hexdigest()
    d=ROOT/"evidence/admission/project-development/dispatch"
    current=json.loads((d/"current.json").read_bytes())
    view=json.loads((d/current["dispatch"]["path"]).read_bytes())
    versions=json.loads((d/current["registry"]["path"]).read_bytes())["records"]
    original=versions.get(node,{})
    if node not in view["ready_product_cards"] and original.get("status")!="ACCEPTED":
        raise ValueError("Card not READY")
    card=next(r for r in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if r["id"]==node)
    components=[f"adapters/source/class_{kind[1:]}/__init__.py","adapters/source/scoped.py","adapters/source/_source_port.py",
                "tests/sources/signal_sources.py","tests/sources/scoped_fixture.py","tests/catalog/source_fixture.py"]
    manifest=dict(node_id=node,producer_id="Codex /root/platform",tested_at=datetime.now(timezone.utc).isoformat(),
                  inputs={k:digest(inputs/k) for k in card["detail"]["inputs"]},
                  components={k:digest(ROOT/k) for k in components},upstream_subjects={k:versions[k]["subject_sha256"] for k in card["deps"]},
                  evidence={p.name:digest(p) for p in out.iterdir() if p.is_file()},assertions=len(checks),passed=len(checks),
                  scope="Local tenant-bound PG M03 authorization, SQLite source journal and physical synthetic trace/partition revisions",
                  limits="Enterprise source qualification, remote collectors and production brokers are outside this run",
                  replay="service/python -I -B tests/sources/signal_sources.py .runtime/verified <pg-bin> <new-dir> "+kind)
    if original.get("status")=="ACCEPTED":
        manifest.update(purpose="read_only_replay",accepted_subject_sha256=original["subject_sha256"])
    (out/"manifest.json").write_bytes(json.dumps(manifest,ensure_ascii=False,indent=2).encode()+b"\n")
    print(node,len(checks),digest(out/"manifest.json"))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:4]),sys.argv[4])
