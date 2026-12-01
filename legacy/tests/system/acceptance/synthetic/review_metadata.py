"""Independent ordinary-client review of native metadata lifecycle and transport shutdown."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory,gettempdir
from time import sleep

ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/sources")]
from adapters.source.class_2 import open_source
from adapters.source.metadata_http import MetadataAccess,serve
from scoped_fixture import scoped_fixture
from ingestion import descriptor


def inspect(out):
    out.mkdir(parents=True,exist_ok=False)
    module=ROOT/"adapters/source/metadata_http.py"
    original=sha256(module.read_bytes()).hexdigest()
    rows=[]
    def check(name,observed,wanted):
        rows.append(dict(check=name,observed=observed,expected=wanted,passed=observed==wanted))
    with TemporaryDirectory(prefix="eaief-source-second-reader-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp);store=home/"review.sqlite"
        records={}
        with closing(sqlite3.connect(store)) as db,db:
            db.execute("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
            for asset in ("ops-morning","ops-evening","other-team"):
                tenant="site_west" if asset=="other-team" else "site_east"
                raw=json.dumps(dict(asset_id=asset,published_revision=1,owner="synthetic-ops",
                                    parents=["schedule"],locator="catalog://"+asset+"@1"),separators=(",",":"),sort_keys=True).encode()
                db.execute("INSERT INTO native_record VALUES(?,?,1,'analyst',?)",(tenant,asset,raw))
                records[tenant,asset]=sha256(raw).hexdigest()
        pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
        policy=dict(record_store=store.name,scopes=["assets:read"],min_revision=1)
        with scoped_fixture(ROOT/".runtime/verified",pg,home,"S02",policy=policy) as (catalog,ledger,set_grant,admin,observer):
            for (tenant,asset),pin in records.items():
                ledger.event(tenant,asset,1,{"native_sha256":pin},acl=["analyst"])
            token=secrets.token_urlsafe(32)
            native=open_source(catalog,home)
            original_call=native.call
            calls=[]
            def observe(op,*args,**kwargs):
                calls.append(op)
                return original_call(op,*args,**kwargs)
            native.call=observe
            v2=descriptor("catalog","independent-reviewer",1,True)
            v1=dict(v2,contract_version="1.0",connector_version="old")
            svc=MetadataAccess(native,catalog.registry._check,[v1,v2],token)
            def request(port,path,version="2.0",body=None):
                with closing(HTTPConnection("127.0.0.1",port,timeout=5)) as client:
                    client.request("GET" if body is None else "POST",path,headers={
                        "Authorization":"Bearer "+token,"EAIEF-Adapter-Version":version},body=json.dumps(body).encode() if body else None)
                    response=client.getresponse()
                    return response.status,json.loads(response.read())
            with serve(svc,stream_seconds=8) as port:
                status,one=request(port,"/metadata/page")
                check("first native authorized reference",[status,one["refs"][0]["id"]],[200,"ops-morning"])
                _,two=request(port,"/metadata/page?cursor="+one["cursor"])
                check("second native reference",two["refs"][0]["id"],"ops-evening")
                before=calls.count("change_feed")
                _,warm=request(port,"/metadata/page")
                check("warm callback hits native source again",warm["refs"]==one["refs"] and calls.count("change_feed")>before,True)
                check("old version cannot consume other version's cursor",request(port,"/metadata/page?cursor="+one["cursor"],"1.0")[0],403)
                check("registered source validation under its own version",request(port,"/metadata/validate","1.0",v1)[0],200)
                check("mismatched negotiated descriptor is rejected",request(port,"/metadata/validate","1.0",v2)[0],422)
                stream=HTTPConnection("127.0.0.1",port,timeout=4)
                stream.request("GET","/metadata/events",headers={"Authorization":"Bearer "+token,"EAIEF-Adapter-Version":"2.0","Last-Event-ID":two["cursor"]})
                response=stream.getresponse()
                check("idle ordinary stream is subscribed",response.status,200)
            reads_at_exit=len(calls)
            sleep(.4)
            check("no native reads after transport close",len(calls)-reads_at_exit,0)
            stream.close()
            # Explicit source-owner withdrawal through native ledger and registration; the service is still valid.
            with serve(svc,stream_seconds=.5) as port:
                registry_store=home/"source_refs.sqlite"
                with closing(sqlite3.connect(registry_store)) as authority,authority:
                    authority.execute("UPDATE session_binding SET expires=unixepoch()+2 WHERE tenant='site_east' AND actor='analyst'")
                    expires,=authority.execute("SELECT expires FROM session_binding WHERE tenant='site_east' AND actor='analyst'").fetchone()
                check("source identity valid before expiry",request(port,"/metadata/page")[0],200)
                with closing(sqlite3.connect(registry_store.resolve().as_uri()+"?mode=ro",uri=True)) as clock:
                    while clock.execute("SELECT unixepoch()").fetchone()[0]<expires:
                        sleep(.05)
                check("naturally expired identity closes warm continuation",request(port,"/metadata/page?cursor="+one["cursor"]),
                      (403,{"status":"unavailable"}))
                with closing(sqlite3.connect(registry_store)) as authority,authority:
                    authority.execute("UPDATE session_binding SET expires=unixepoch()+1800 WHERE tenant='site_east' AND actor='analyst'")
                check("renewed native identity has a fresh ordinary page",request(port,"/metadata/page")[0],200)
                set_grant(2,False)
                status,after=request(port,"/metadata/page?cursor="+one["cursor"])
                check("withdrawn source does not return warm continuation",[status,after],[403,{"status":"unavailable"}])
            with closing(sqlite3.connect(ledger.path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                check("native grant readback",list(db.execute("SELECT epoch,allowed FROM grants WHERE tenant='site_east' AND principal='analyst'").fetchone()),[2,0])
            native.call("close")
    result=dict(reviewer="Codex /root/caseflows, independent of metadata implementation",reviewed_sha256=original,
                source_unchanged_during_review=original==sha256(module.read_bytes()).hexdigest(),checks=rows,
                count=len(rows),failed=[r["check"] for r in rows if not r["passed"]])
    (out/"review.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),"utf8")
    print(json.dumps({"count":len(rows),"failed":result["failed"]}),flush=True)


if __name__=="__main__":
    inspect(Path(sys.argv[1]).resolve())
