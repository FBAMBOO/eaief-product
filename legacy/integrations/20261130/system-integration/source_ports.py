"""Compare six locally backed source classes with independent native records and current readback."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import time

ROOT=Path(__file__).resolve().parents[2].parent
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/sources")]
from qualified_records import SCHEMAS,build,encode,prepare
from scoped_fixture import scoped_fixture


def run(kind,inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def expect(label,got,want):
        checks.append(dict(observation=label,actual=got,expected=want,passed=got==want))
        if got!=want:raise AssertionError(checks[-1])
    with TemporaryDirectory(prefix="eaief-source-sim-",ignore_cleanup_errors=True) as scratch:
        folder=Path(scratch)
        if kind=="S11":
            tenant="site_east"; key="record-A"; acl=["analyst","local-reader"]
            digest=sha256(encode(acl)).hexdigest()
            entry=dict(epoch=5,decision="allow",acl=acl)
            policy=dict(resource=key,delegation="read-one",policy_epoch=5,acl_sha256=digest)
            body=dict(tenant=tenant,actor="analyst",delegation="read-one",enabled=True,epoch=5,revision=1,
                      expires=int(time())+1800,acl_sha256=digest,decision_sha256=sha256(encode(entry)).hexdigest())
            with closing(sqlite3.connect(folder/"iam.sqlite")) as db,db:
                db.execute("CREATE TABLE authority_version(tenant,resource,revision INTEGER,body BLOB,PRIMARY KEY(tenant,resource,revision))")
                db.execute("CREATE TABLE active_delegation(tenant,actor,resource,body BLOB,PRIMARY KEY(tenant,actor,resource))")
                db.execute("INSERT INTO authority_version VALUES(?,?,?,?)",(tenant,key,1,encode(entry)))
                db.execute("INSERT INTO active_delegation VALUES(?,?,?,?)",(tenant,"analyst",key,encode(body)))
            expected=dict(principal="analyst",tenant=tenant,resource=key,delegation="read-one",epoch=5,policy_sha256=digest)
        else:
            key,extra,_=prepare(kind)
            policy=dict(record_store="governed.sqlite",**extra)
            with closing(sqlite3.connect(folder/"governed.sqlite")) as db,db:
                db.execute("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
                db.executescript(SCHEMAS[kind])
                state,expected=build(kind,db,folder,key,1,"positive")
                db.execute("INSERT INTO native_record VALUES(?,?,?,?,?)",("site_east",key,1,"analyst",encode(state)))
        with scoped_fixture(inputs,pg,folder,kind,policy=policy) as (catalog,ledger,set_grant,admin,observer):
            pg_id=str(admin.execute("select system_identifier from pg_control_system()").fetchone()[0])
            event={} if kind=="S11" else {"native_sha256":sha256(encode(state)).hexdigest()}
            ledger.event("site_east",key,1,event,acl=["analyst"])
            source=import_module("adapters.source.class_"+str(int(kind[1:]))).open_source(catalog,folder)
            expect("authorized scalar source",source.call("fetch",key),expected)
            expect("current source snapshot",source.call("snapshot"),{key:expected})
            expect("current resource visibility",source.call("discover"),[key])
            expect("original change feed",[(r["key"],r["revision"]) for r in source.call("changes")],[(key,1)])
            expect("actual source epoch",source.call("health")["epoch"],1)
            with closing(sqlite3.connect(ledger.path.as_uri()+"?mode=ro",uri=True)) as db:
                original=db.execute("SELECT tenant,key,revision,op FROM events ORDER BY seq").fetchall()
            expect("independent producer event",[(r[0],r[1],r[2]) for r in original],[("site_east",key,1)])
            ledger.event("site_east",key,2,{},"delete",acl=["analyst"])
            deleted=source.call("tombstones")
            expect("deletion from native feed",[(x["key"],x["revision"]) for x in deleted],[(key,2)])
            expect("snapshot after deletion",source.call("snapshot"),{})
            with closing(sqlite3.connect(ledger.path.as_uri()+"?mode=ro",uri=True)) as db:
                records=db.execute("SELECT seq,tenant,key,revision,op FROM events ORDER BY seq").fetchall()
            gate=observer.execute("SELECT tenant,source_key,entity_id,revision,authorized FROM eaief_catalog.source_evidence ORDER BY 1,2,3,4").fetchall()
            expect("named independent PG grant",any(x[2]=="@adapter/analyst" and x[-1] for x in gate),True)
        (out/"native.json").write_bytes(json.dumps(dict(cluster=pg_id,native_events=records,authority_rows=gate),indent=2).encode())
    (out/"checks.json").write_bytes(json.dumps(checks,ensure_ascii=False,indent=2).encode())
    print(kind,len(checks))


if __name__=="__main__":
    run(sys.argv[1],*(Path(x).resolve() for x in sys.argv[2:]))
