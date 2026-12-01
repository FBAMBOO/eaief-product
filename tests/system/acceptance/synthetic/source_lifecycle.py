"""Exercise an ordinary authenticated metadata consumer as a source owner ends its access."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
import gc
import json
import secrets
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[4]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/sources")]
from adapters.source.class_2 import open_source
from adapters.source.metadata_http import MetadataAccess, serve
from ingestion import descriptor
from scoped_fixture import scoped_fixture

def dump(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":")).encode()

def run(out):
    checks=[]
    def check(case,name,actual,expected):
        checks.append(dict(case=case,test=name,actual=actual,expected=expected,passed=actual==expected))
        assert actual==expected,(name,actual,expected)

    with TemporaryDirectory(prefix="eaief-metadata-source-") as tmp:
        home=Path(tmp)
        path=home/"catalog.sqlite"
        key="capacity-plan"; other="resource-report"
        policy=dict(record_store=path.name,scopes=["assets:read"],min_revision=1)
        native=[]
        with closing(sqlite3.connect(path)) as db,db:
            db.execute("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
            for tenant,asset in [("site_east",key),("site_east",other),("site_west","west-asset")]:
                body=dump(dict(asset_id=asset,published_revision=1,owner="catalog-owner",parents=["metadata-root"],locator="catalog://"+asset+"@1"))
                db.execute("INSERT INTO native_record VALUES(?,?,1,'analyst',?)",(tenant,asset,body))
                native.append((tenant,asset,sha256(body).hexdigest()))
        pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
        with scoped_fixture(ROOT/".runtime/verified",pg,home,"S02",policy=policy) as (catalog,ledger,set_grant,admin,observer):
            for tenant,asset,checksum in native:
                ledger.event(tenant,asset,1,{"native_sha256":checksum},acl=["analyst"])
            registry=catalog.registry
            v2=descriptor("catalog","source-steward",1,True)
            v1=dict(v2,contract_version="1.0",connector_version="legacy-1")
            token=secrets.token_urlsafe(32)
            source=open_source(catalog,home)
            service=MetadataAccess(source,registry._check,[v1,v2],token)
            ac2="T-AC02-P"; ac11="T-AC11-R"
            with serve(service,stream_seconds=20) as port:
                def request(route,*,ver="2.0",data=None,credential=token):
                    headers={"Authorization":"Bearer "+credential,"EAIEF-Adapter-Version":ver}
                    with closing(HTTPConnection("127.0.0.1",port,timeout=30)) as http:
                        http.request("POST" if data is not None else "GET",route,body=None if data is None else dump(data),headers=headers)
                        res=http.getresponse()
                        return res.status,json.loads(res.read())
                for v in ["1.0","2.0"]:
                    code,h=request("/metadata/handshake",ver=v)
                    check(ac2,"registered adapter handshake "+v,(code,h["version"],h["scope"],h["mode"]),(200,v,"S02","metadata_only"))
                code,h=request("/metadata/validate",data=v2)
                check(ac2,"valid registered schema over HTTP",(code,h["status"]),(200,"valid"))
                for version,data,expected in [("2.0",{"id":key},"INVALID_SCHEMA"),("3.0",v2,"VERSION_UNSUPPORTED")]:
                    code,h=request("/metadata/validate",ver=version,data=data)
                    check(ac2,"invalid input contract "+expected,(code,h["status"]),(422,expected))
                code,h=request("/metadata/validate",ver="1.0",data=v2)
                check(ac2,"schema version agrees with negotiated version",(code,h["status"]),(422,"VERSION_UNSUPPORTED"))
                check(ac2,"raw bulk operation outside metadata scope",request("/metadata/export"),(403,{"status":"unavailable"}))
                code,first=request("/metadata/page")
                code2,second=request("/metadata/page?cursor="+first["cursor"])
                _,warm=request("/metadata/page")
                refs=first["refs"]+second["refs"]
                check(ac2,"authorized metadata refs returned by same HTTP-to-source calls",
                      [code,code2,[r["id"] for r in refs],sorted({r["tenant"] for r in refs})],[200,200,[key,other],["site_east"]])
                check(ac2,"reference fields only",sorted(refs[0]),["event","id","revision","tenant","type"])
                check(ac2,"same request traced at source and egress",
                      [r["channel"] for r in service.audit if r.get("request")==first["request"]],["source","egress"])
                check(ac11,"ordinary consumer warm page",warm["refs"],first["refs"])
                check(ac11,"cached ref was reopened against authorized native source",any(r["channel"]=="cache" for r in service.audit),True)
                with closing(HTTPConnection("127.0.0.1",port,timeout=30)) as stream:
                    stream.request("GET","/metadata/events",headers={"Authorization":"Bearer "+token,"EAIEF-Adapter-Version":"2.0","Last-Event-ID":first["cursor"]})
                    resp=stream.getresponse()
                    lines=[resp.readline() for _ in range(4)]
                    event=json.loads(lines[2].removeprefix(b"data: ").strip())
                    check(ac11,"current SSE subscription resumed after first visible record",(resp.status,resp.getheader("Content-Type"),event),(200,"text/event-stream",refs[1]))
                    set_grant(2,False)
                    trailing=resp.read()
                    check(ac11,"open subscription ended without more records after source owner revoked",len(trailing),0)
                new_caller=request("/metadata/page",credential=secrets.token_urlsafe(20))
                for name,route in [("warm page","/metadata/page"),("continuation","/metadata/page?cursor="+first["cursor"]),("subscription","/metadata/events")]:
                    check(ac11,name+" after owner ended grant",request(route),new_caller)
                check(ac11,"unavailable reader receives empty disclosure",new_caller,(403,{"status":"unavailable"}))
                with closing(sqlite3.connect(ledger.path.resolve().as_uri()+"?mode=ro",uri=True)) as witness:
                    row=witness.execute("SELECT epoch,allowed FROM grants WHERE tenant='site_east' AND principal='analyst'").fetchone()
                check(ac11,"source native revoked table",list(row),[2,0])
                check(ac11,"ordinary SSE exit observed by server",any(v["channel"]=="stream-end" and v["fields"]==0 for v in service.audit),True)
                check(ac11,"denied egress metadata fields",sum(v["fields"] for v in service.audit if v["channel"]=="denial"),0)
            audit=list(service.audit)
            durable_file_count=len(list(home.glob("*.sqlite")))
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as observer_db:
                independent=observer_db.execute("SELECT tenant,object_id,revision FROM native_record ORDER BY tenant,object_id").fetchall()
            check(ac2,"independent native catalog includes distinct source tenant",[r[1] for r in independent],[key,other,"west-asset"])
            check(ac2,"cache stores typed metadata only",all(set(ref)==set(refs[0]) for ref in service.cache.values()),True)
        gc.collect()
    out.mkdir(parents=True,exist_ok=False)
    def save(name,obj):
        (out/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    save("checks.json",checks)
    save("native.json",dict(source_rows=independent,audit=audit,source_sqlite_count=durable_file_count,durable_metadata_cache=False))
    save("manifest.json",dict(environment="loopback/SIM PG and original native SQLite catalog",checks=len(checks),
            source=sha256((ROOT/"adapters/source/metadata_http.py").read_bytes()).hexdigest(),producer=sha256(Path(__file__).read_bytes()).hexdigest(),
            raw={f:sha256((out/f).read_bytes()).hexdigest() for f in ("checks.json","native.json")}))
    print(len(checks),"assertions")

if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
