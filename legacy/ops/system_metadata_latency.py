"""Measure ordinary lookup and source-owner withdrawal over loopback HTTP on the registered package."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
import json
from math import ceil
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory,gettempdir
from time import perf_counter_ns


def run(home,out,registered):
    setup=json.loads(registered.read_bytes())
    root=next(p for p in registered.parents if (p/"ops/system_dispatch.py").is_file())
    for name in ("tests/sources/scoped_fixture.py","tests/sources/ingestion.py"):
        pin=setup["assets"][name]
        raw=(root/pin["path"]).read_bytes()
        assert sha256(raw).hexdigest()==pin["sha256"]
        target=home/name
        if not target.exists():target.write_bytes(raw)
        assert raw==target.read_bytes()
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/sources"),str(home/"tests/catalog")]
    from scoped_fixture import scoped_fixture
    from ingestion import descriptor
    from adapters.source.class_2 import open_source
    from adapters.source.metadata_http import MetadataAccess,serve
    pg=Path(gettempdir()).resolve()/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    with TemporaryDirectory(dir=home) as tmp:
        work=Path(tmp)
        native=work/"catalog.sqlite"
        body=json.dumps(dict(asset_id="plan",published_revision=1,owner="catalog-owner",parents=[],locator="catalog://plan@1"),separators=(",",":"),sort_keys=True).encode()
        with closing(sqlite3.connect(native)) as db,db:
            db.execute("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
            db.execute("INSERT INTO native_record VALUES('site_east','plan',1,'analyst',?)",(body,))
        policy=dict(record_store=native.name,scopes=["assets:read"],min_revision=1)
        with scoped_fixture(home/".runtime/verified",pg,work,"S02",policy=policy) as (cat,ledger,grant,_,view):
            ledger.event("site_east","plan",1,{"native_sha256":sha256(body).hexdigest()},acl=["analyst"])
            token=secrets.token_urlsafe(32)
            svc=MetadataAccess(open_source(cat,work),cat.registry._check,[descriptor("catalog","source-steward",1,True)],token)
            rows=[]
            with serve(svc) as port:
                for phase in ("allowed","withdrawn"):
                    if phase=="withdrawn":grant(2,False)
                    for n in range(100):
                        route=("/metadata/handshake","/metadata/page")[n%2]
                        started=perf_counter_ns()
                        with closing(HTTPConnection("127.0.0.1",port,timeout=15)) as client:
                            client.request("GET",route,headers={"Authorization":"Bearer "+token,"EAIEF-Adapter-Version":"2.0"})
                            response=client.getresponse()
                            value=json.loads(response.read())
                        elapsed=perf_counter_ns()-started
                        assert response.status==(200 if phase=="allowed" else 403)
                        if phase=="withdrawn":assert value=={"status":"unavailable"}
                        rows.append(dict(phase=phase,route=route,sequence=n,status=response.status,body=value,elapsed_ns=elapsed))
                history=view.execute("select revision,attested,authorized,body from eaief_catalog.source_evidence where entity_id='@adapter/analyst' order by revision").fetchall()
            denied=[a for a in svc.audit if a["channel"]=="denial"]
            assert len(denied)==len({a["request"] for a in denied})==100 and all(a["fields"]==0 for a in denied)
            p95={phase:sorted(r["elapsed_ns"] for r in rows if r["phase"]==phase)[ceil(.95*100)-1]/1e6 for phase in ("allowed","withdrawn")}
            raw=dict(rows=rows,service_audit=list(svc.audit),source_grants=history,p95_ms=p95)
            (out/"native.json").write_text(json.dumps(raw,ensure_ascii=False,indent=2),"utf8")

if __name__=="__main__":
    run(*map(Path,sys.argv[1:]))
