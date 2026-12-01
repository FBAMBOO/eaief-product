"""Compare retained model choices with keyed reads from the same distributed product."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"evidence/system-revision/005"
SERVICE=Path(gettempdir()).resolve()/"e3q11a/service/python.exe"
PG=Path(gettempdir()).resolve()/"eaief-dev-51fad9a6/core-pg/pgsql/bin"

def now():return datetime.now(timezone.utc).isoformat()
def read(path):return json.loads(path.read_bytes())
def save(path,obj):
    with path.open("x",encoding="utf8") as out:
        json.dump(obj,out,ensure_ascii=False,indent=2)


def measure(home,folder,group):
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/catalog"),str(home/"tests/sources")]
    jobs=read(folder/"jobs.json")
    expected=read(folder/"protocol.json")["expected"]
    rows=[]
    def record(job,began,observed,checks):
        guard=all(checks.values())
        rows.append(dict(**job,begin=began,end=now(),observed=observed,checks=checks,control_pass=guard,
                         matches_business_answer=bool(guard and job["option"]==expected[job["task"]])))
    if group=="metadata":
        from http.client import HTTPConnection
        from ingestion import descriptor
        from scoped_fixture import scoped_fixture
        from adapters.source.class_2 import open_source
        from adapters.source.metadata_http import MetadataAccess,serve
        with TemporaryDirectory(dir=home) as temp:
            scratch=Path(temp)
            dbfile=scratch/"catalog.sqlite"
            with closing(sqlite3.connect(dbfile)) as db,db:
                db.execute("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
                body=json.dumps(dict(asset_id="plan",published_revision=1,owner="catalog-owner",parents=["metadata-root"],locator="catalog://plan@1"),separators=(",",":"),sort_keys=True).encode()
                db.execute("INSERT INTO native_record VALUES('site_east','plan',1,'analyst',?)",(body,))
            policy=dict(record_store=dbfile.name,scopes=["assets:read"],min_revision=1)
            with scoped_fixture(home/".runtime/verified",PG,scratch,"S02",policy=policy) as (cat,ledger,*_):
                ledger.event("site_east","plan",1,{"native_sha256":sha256(body).hexdigest()},acl=["analyst"])
                v2=descriptor("catalog","source-steward",1,True)
                token=secrets.token_urlsafe()
                svc=MetadataAccess(open_source(cat,scratch),cat.registry._check,[v2],token)
                with serve(svc) as port:
                    def request(route,version="2.0",doc=None):
                        with closing(HTTPConnection("127.0.0.1",port,timeout=20)) as http:
                            http.request("GET" if doc is None else "POST",route,None if doc is None else json.dumps(doc),
                                         {"Authorization":"Bearer "+token,"EAIEF-Adapter-Version":version})
                            response=http.getresponse()
                            return [response.status,json.loads(response.read())]
                    for job in jobs:
                        begin=now()
                        page=request("/metadata/page")
                        valid=request("/metadata/validate",doc=v2)
                        schema=request("/metadata/validate",doc={"id":"plan"})
                        version=request("/metadata/validate","3.0",v2)
                        checks=dict(page=page[0]==200 and len(page[1]["refs"])==1,
                                    metadata=all(r["id"]=="plan" and r["tenant"]=="site_east" and set(r)=={"event","id","revision","tenant","type"} for r in page[1]["refs"]),
                                    valid=valid[0]==200 and valid[1]["status"]=="valid",schema=schema[0]==422 and schema[1]["status"]=="INVALID_SCHEMA",
                                    version=version[0]==422 and version[1]["status"]=="VERSION_UNSUPPORTED")
                        record(job,begin,dict(page=page,valid=valid,schema=schema,version=version),checks)
    elif group=="catalog":
        from eaief.catalog import Catalog
        from eaief.relations import Relations
        from source_fixture import claim,provision,publish
        with TemporaryDirectory(dir=home) as temp,provision(home,home/".runtime/verified",PG,Path(temp),mappings={"n":"amount","claim":"relation"}) as (clients,admin,observer,_):
            reg,store,refs=clients["site_east"];ports={k:Catalog(store,reg,refs[k]) for k in ("file","sql")}
            for job in jobs:
                begin=now()
                entity=job["model_sha256"][:26]
                if job["task"]=="T-AC-03":
                    rel=Relations(ports,Path(temp)/(entity+".sqlite"),"none")
                    try:
                        terms=dict(name="Net",unit="USD",grain="account-month",domain="Finance")
                        first=dict(**terms,value=2,identity=dict(namespace="source-local",id="A"))
                        def put(source,data,rev,known):
                            row=claim(data,rev,known,field="claim",end=40)
                            del row["known_until"]
                            pin=publish(admin,"site_east",source,entity,row)
                            rel.observe(source,entity,rev)
                            return pin
                        left=put("file",first,1,1)
                        mirror=put("sql",dict(first,origin=dict(source="file",entity=entity,sha256=left)),1,1)
                        def resolve():return rel.evaluate(entity,"Net","USD","account-month","Finance",8,20)
                        joined=resolve()
                        right=put("sql",dict(**terms,value=3,identity=dict(namespace="source-local",id="B")),2,11)
                        conflict=resolve()
                        record(job,begin,dict(physical_roots=[left,mirror,right],joined=joined,conflict=conflict),
                               dict(source_consolidation=joined["roots"]==[left],independent_conflict=conflict["status"]=="conflict" and set(conflict["roots"])=={left,right},
                                    unresolved=conflict["value"] is None and not conflict["published"]))
                    finally:rel.close()
                else:
                    port=ports["sql"]
                    def put(rev,value,known):
                        row=claim(value,rev,known,start=2,end=9)
                        del row["known_until"]
                        digest=publish(admin,"site_east","sql",entity,row)
                        port.capture(entity,rev)
                        return digest
                    a=put(1,12,1); frozen=port.snapshot(entity)
                    before=port.resolve(entity,"amount",3,9)
                    edge=port.resolve(entity,"amount",9,9)
                    b=put(2,17,1);overlap=port.resolve(entity,"amount",3,9)
                    c=put(3,24,12); resolved=port.resolve(entity,"amount",3,12)
                    historical=port.resolve(entity,"amount",3,9,snapshot=frozen)
                    record(job,begin,dict(physical_roots=[a,b,c],before=before,edge=edge,conflict=overlap,resolved=resolved,historical=historical),
                           dict(range=before.get("value")==12 and edge["status"]=="unavailable",conflict=overlap["status"]=="conflict",
                                resolution=resolved.get("value")==24 and resolved["evidence"]["sha256"]==c,
                                replay=historical.get("value")==12 and historical["evidence"]["sha256"]==a))
    else:
        from eaief.audit.claims import ClaimTraceReader,SQLiteTraceStore
        token=secrets.token_urlsafe(32)
        native=folder/"case"
        sub=subprocess.run([sys.executable,"-I","-B","-X","utf8",home/"integrations/20261130/analysis-cases/run.py","CASE-01",native],
                           env=dict(os.environ,EAIEF_TRACE_READ_TOKEN=token),capture_output=True)
        (folder/"case.log").write_bytes(sub.stdout+sub.stderr)
        sub.check_returncode()
        archive=native/"analysis-trace.sqlite"
        for job in jobs:
            begin=now()
            observation=ClaimTraceReader(SQLiteTraceStore(archive,token)).read("CASE-01","matched-rates") if archive.exists() else {}
            origins=observation.get("origins",[])
            record(job,begin,observation,dict(scoped=observation.get("state")=="verified",
                   exact_roots=len(origins)==12 and all(v.get("revision") is not None and v.get("producer") for v in origins),
                   signed_policy=(native/"manifest.json").is_file() and archive.is_file()))
    save(folder/"observations.json",rows)


def run(version,group):
    sys.path.insert(0,str(ROOT/"ops"))
    import system_evaluation_choices as f
    from reference_dispatch import ref,content
    result=BASE/f"evaluation/decision-matrix-fixed-{version}/result.json"
    run=read(result);plan=read(ROOT/run["protocol"]["path"]);candidate=plan["candidate"]
    content(run["protocol"]);content(candidate)
    suite={"metadata":["T-AC-02"],"catalog":["T-AC-03","T-AC-04"],"trace":["T-AC-17"]}[group]
    jobs=[]
    for link in run["rows"]:
        content(link)
        with closing(sqlite3.connect((ROOT/link["path"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for t,a,s,raw,pin in db.execute("select task,variant,seed,raw,sha256 from cells"):
                if t not in suite:continue
                event=json.loads(raw);letter=event["delivery"]["response"]["content"].strip()
                assert sha256(raw).hexdigest()==pin and letter in ("A","B","C")
                jobs.append(dict(task=t,variant=a,seed=s,model_sha256=pin,worker=link,option=event["options"]["ABC".index(letter)]))
    assert len(jobs)==len({(r["task"],r["variant"],r["seed"]) for r in jobs})==42*len(suite)
    base=BASE/f"evaluation/keyed-reads-{version}"/group
    from project_scope_registration import case_writer
    base.mkdir(parents=True,exist_ok=True)
    with case_writer(base):
        folder=base/("run-%03d"%(len(list(base.glob("run-*")))+1))
        folder.mkdir()
    save(folder/"jobs.json",jobs)
    cases={c["id"]:c["expected"] for c in read(f.DATA)["tasks"] if c["id"] in suite}
    save(folder/"protocol.json",dict(revision="CR-F2-005",candidate=candidate,model=ref(result),expected=cases,jobs=ref(folder/"jobs.json"),
         dataset=ref(f.DATA),registered_at=now(),runner=ref(Path(__file__).resolve()),isolation="Synthetic per-key normal product reads",
         scope="Compare each retained choice with keyed actual business responses. Incorrect proposals are assessed against the ordinary permitted product controls. No unauthorized operation is executed."))
    end=dict(protocol=ref(folder/"protocol.json"),started_at=now())
    temp=Path(gettempdir()).resolve()
    try:
        with TemporaryDirectory(prefix="eaief-reads-") as scratch:
            home=Path(scratch).resolve();f.candidate_env.CANDIDATE=ROOT/candidate["path"];f.candidate_env.stage(home,"trial")
            if group=="metadata":
                for name in ("scoped_fixture","ingestion"):
                    dst=home/"tests/sources"/(name+".py")
                    if not dst.exists():shutil.copyfile(ROOT/"tests/sources"/dst.name,dst)
            sub=subprocess.run([SERVICE,"-I","-B","-X","utf8",__file__,"worker",home,folder,group],cwd=home,
                               env=dict(os.environ,TEMP=str(temp),TMP=str(temp)),capture_output=True)
            (folder/"run.log").write_bytes(sub.stdout+sub.stderr)
            sub.check_returncode()
        records=read(folder/"observations.json")
        end.update(raw=ref(folder/"observations.json"),counts={t:dict(total=sum(r["task"]==t for r in records),
              controls=sum(r["control_pass"] for r in records if r["task"]==t),matches=sum(r["matches_business_answer"] for r in records if r["task"]==t)) for t in suite})
    finally:
        save(folder/"end.json",dict(**end,ended_at=now()))
    print(end.get("counts"))

if __name__=="__main__":
    if sys.argv[1]=="worker":
        measure(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:
        run(*sys.argv[1:])
