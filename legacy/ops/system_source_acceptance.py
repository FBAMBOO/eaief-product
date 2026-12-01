"""Run the normal AC-02 source, registry and restart flows on the distributed 016-r2 library."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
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
from tempfile import gettempdir,TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"evidence/system-revision/005"
PKG=BASE/"release-016/r2/candidate/EAIEF-REF.zip"
TEMP=Path(gettempdir())
SERVICE=TEMP/"e3q11a/service/python.exe"
FROZEN=ROOT/"tests/system/acceptance/synthetic/source_lifecycle.py"
HISTORY=ROOT/"evidence/revised-generic/20261130/f4/historical-observations.json"
CASES=ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json"


def now():return datetime.now(timezone.utc).isoformat()


def ref(p):return dict(path=p.relative_to(ROOT).as_posix(),sha256=sha256(p.read_bytes()).hexdigest())


def read(p):return json.loads(p.read_bytes())


def save(p,x):
    with p.open("x",encoding="utf8") as f:json.dump(x,f,indent=2,ensure_ascii=False)


def event(seq,tenant,revision,op,val):
    return dict(cursor=seq,tenant=tenant,id="scoped-asset",version=revision,kind=op,value=val)


def restart(home,work,out):
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/catalog"),str(home/"tests/sources")]
    from adapters.source import SourceSync
    from eaief.catalog import Catalog
    from feed_fixture import feeds
    from ingestion import descriptor
    from source_fixture import claim,provision,publish
    pg=TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    plan=read(out/"protocol.json")
    rows=plan["ordinary_change_events"]
    result=[]
    with provision(home,home/".runtime/verified",pg,work,mappings={"permit":"feed"}) as (clients,admin,observer,_),feeds(work) as (native,send,requests):
        for tenant,channel in (("site_east","api"),("site_west","file"),("site_east","sql")):
            reg,store,refs=clients[tenant]
            cat=Catalog(store,reg,refs[channel])
            d=descriptor(channel,"analyst",1,True);d["tenant"]=tenant
            protocol={"api":dict(protocol="loopback-http",port=native["port"],max_response_bytes=10000),
                      "file":dict(protocol="json-file",location=native["json"].name),
                      "sql":dict(protocol="sqlite-readonly",location=native["sql"].name)}[channel]
            body=dict(actor="analyst",descriptor=d,epoch=1,deletions_observable=True,**protocol)
            assertion=claim(body,1,1,field="permit",end=2**53-1);del assertion["known_until"]
            publish(admin,tenant,channel,"@feed/analyst",assertion)
            cat.capture("@feed/analyst",1)
            dbpath=out/(tenant+"-"+channel+".sqlite")
            def connect():return SourceSync(cat,dbpath,work,lambda k:native["token"] if k=="credential-index/"+channel else None)
            def checkpoint():
                with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as db:
                    return dict(events=db.execute("SELECT count(*) FROM seen_events").fetchone()[0],
                        cursor=db.execute("SELECT cursor FROM checkpoints").fetchone()[0],
                        current=db.execute("SELECT id,version,state,value FROM objects ORDER BY id").fetchall())
            records=[]
            for label,upto in (("create",2),("change",4),("replayed_watermark",4),("tombstone",5),("reopen_and_repeat",5)):
                send(rows[:upto])
                port=connect()
                try:
                    sync=port.sync()
                    reg._check("SourceDescriptor",sync["descriptor"])
                    actual=port.snapshot()
                finally:port.close()
                expected=[e for e in rows[:upto] if e["tenant"]==tenant]
                last=expected[-1]
                assert actual==({} if last["kind"]=="delete" else {"scoped-asset":last["value"]})
                state=checkpoint()
                assert state["cursor"]==last["cursor"] and state["events"]==len(expected)
                if label in ("replayed_watermark","reopen_and_repeat"):assert not sync["events"] and state==records[-1]["storage"]
                records.append(dict(stage=label,sync=sync,snapshot=actual,storage=state))
            result.append(dict(tenant=tenant,adapter=channel,stages=records,checkpoint=ref(dbpath)))
    save(out/"restart.json",result)


def proposal(home,work,out):
    sys.path[:0]=[str(home/"src"),str(home/"tests/registry"),str(home/".runtime/verified/F11/f1/p01")]
    import rfc8785
    from test_p01 import DEFS,TYPES,checked,sample
    from fixture import allow,initialize,reference,session
    from eaief.registry import TypeRegistry,digest,references
    kind="asset" if "asset" in TYPES else sorted(TYPES)[0]
    spec=TYPES[kind]
    name=spec["payload_schema"].split("/")[-1]
    schemas=home/".runtime/verified/F11/contracts"
    original=out/"registry.sqlite";initialize(original)
    tokens={k:secrets.token_urlsafe(32) for k in ("schema","analyst")}
    entities={k:TypeRegistry(schemas,original,v) for k,v in tokens.items()}
    old="approved-legacy";new="proposed-reading";actor="SIM:analyst";op="SIM:operator"
    digest_schema=digest(DEFS[name]);sample_body=sample(DEFS[name])
    with closing(sqlite3.connect(original)) as db,db:
        session(db,tokens["schema"],"SIM",op,"schema_steward");session(db,tokens["analyst"],"SIM",actor,"steward")
        ex=read(schemas/"examples.v2.json")["InformationObject"]
        profile={k:deepcopy(ex[k]) for k in ("source","authority_scope","temporal","access_policy_ref","sensitivity","owner","retention")}
        profile["source"]["source_id"]="offline-source"
        profile["authority_scope"]["scope"]["resource_ids"]=[new]
        actors=[op,actor]
        source=reference(db,"SIM","source","offline-source",1,actors,information_profile=profile)
        proof=reference(db,"SIM","evidence","approved-metadata",1,actors)
        schema=reference(db,"SIM","artifact","schema-"+kind,1,actors,digest=digest_schema)
        passed=reference(db,"SIM","validation","validate-"+kind,1,actors,status="pass",subject_digest=digest_schema,producer_ref="SIM:M09")
        for p in references(sample_body):
            p["tenant"]="SIM"
            reference(db,"SIM",p["kind"],p["id"],p["revision"],actors,**{k:v for k,v in p.items() if k not in ("tenant","kind","id","revision")})
        for person,method,key in [(op,"register_type",kind),(op,"import_legacy",old),(op,"migrate",old),(op,"read",old),
                                  (actor,"read",old),(actor,"propose_information",new),(actor,"read",new)]:allow(db,"SIM",person,method,key)
    registered=sample(DEFS["TypeRegistration"])
    registered.update(id="type:"+kind,type_id=kind,schema_version="2.0",tenant="SIM",taxonomy_tags=[spec["taxonomy"]],
        owner_ref=op,producer_ref="SIM:M02",schema_digest=digest_schema,payload_schema_ref=schema,test_refs=[passed],approved_revision=None)
    registered["authority_scope"]["scope"]["environment"]="SIM"
    admin=entities["schema"];analyst=entities["analyst"]
    for rev,status in enumerate(("proposed","validated","registered"),1):
        registered.update(revision=rev,status=status,approved_revision=rev if rev==3 else None)
        assert admin.register(registered)==rev
    row=dict(namespace="SIM",id=old,revision=1,taxonomy=spec["taxonomy"],schema_version="1.0",type_id=kind,payload=sample_body)
    assert admin.import_legacy(row)==admin.import_legacy(row)==1
    def tables():
        with closing(sqlite3.connect(original.as_uri()+"?mode=ro",uri=True)) as audit:
            return {table:[digest([bytes(v).hex() if isinstance(v,bytes) else v for v in rec]) for rec in audit.execute("SELECT * FROM "+table+" ORDER BY rowid")]
                    for table in ("object_revision","object_head","migration_event","information_revision","legacy_original")}
    before=tables()
    preview=admin.preview(old,1)
    assert analyst.read(old,1)==row and before==tables() and preview["after"]["payload"]==sample_body
    cmd=dict(type=kind,type_version="2.0",content=sample_body,source_ref=source,evidence_refs=[proof])
    info=analyst.propose(new,cmd);checked("InformationObject",info)
    assert analyst.read_information(new,1)==analyst.resolve(info["subject_ref"])==info
    assert info["lifecycle_state"]=="raw" and info["epistemic_status"]=="assertion" and info["trust_assessment"]["status"]=="unverified"
    save(out/"proposal.json",dict(kind=kind,input=row,heads_during_preview=before,heads_after_proposal=tables(),preview=preview,
         submitted=cmd,typed=info,canonical_sha256=sha256(rfc8785.dumps(info)).hexdigest()))


def run(out):
    out.mkdir(exist_ok=False,parents=True)
    old=read(HISTORY)["system_cases"]
    n=next(x for x in old if "T-AC02-N" in [v for v in x.values() if type(v) is str])
    archived=[]
    for src in n["sources"]:
        source=ROOT/src["path"];assert ref(source)["sha256"]==src["sha256"]
        lines=source.read_text("utf8").splitlines()
        archived.append(dict(source=ref(source),rows=[dict(row=x["row"],sha256=sha256(lines[x["row"]-1].encode("utf8")).hexdigest()) for x in src["observed_rows"]]))
    save(out/"historical-N.json",dict(coverage="Prior artifact readback only. No new execution of specialist security scenarios.",index=ref(HISTORY),origins=archived))
    cards=next(n["detail"] for n in read(CASES)["nodes"] if n["id"]=="W12-A02")
    rows=[event(1,"site_east",1,"upsert","east-v1"),event(2,"site_west",1,"upsert","west-v1"),
          event(3,"site_east",2,"upsert","east-v2"),event(4,"site_west",2,"upsert","west-v2"),event(5,"site_east",3,"delete",None)]
    (out/"driver.py").write_bytes(Path(__file__).read_bytes())
    save(out/"protocol.json",dict(revision="CR-F2-005",candidate=ref(PKG),registered_at=now(),data_origin="SYNTHETIC",node=cards["id"],
         conditions=cards["system_cases"],dag=ref(CASES),original_http=ref(FROZEN),driver=ref(out/"driver.py"),ordinary_change_events=rows,
         dataset=ref(ROOT/".runtime/verified/F11/contracts/examples.v2.json"),historical_specialist_refs=ref(out/"historical-N.json"),
         expected="Legacy/current handshake; typed five-field scoped refs; no bulk metadata export; explicit invalid contract error, source and egress linked. Three actual isolated adapters, matching cursor replay adds no version and a tombstone survives reopen. Legal migration preview zero writes, typed v2 proposal remains raw and unverified. Specialist negative input not replayed.",
         supersedes_failed_attempts=[ref(p) for p in sorted(out.parent.glob("run-*/failure.json"))]))
    registration=ref(out/"protocol.json");started=now()
    save(out/"start.json",dict(started_at=started,registration=registration,candidate=ref(PKG)))
    try:
        sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
        import candidate_env
        with TemporaryDirectory(prefix="a02r2-",ignore_cleanup_errors=True) as temp:
            work=Path(temp).resolve();home=work/"home";home.mkdir()
            candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
            for f in [FROZEN,ROOT/"tests/registry/fixture.py"]:
                dest=home/f.relative_to(ROOT)
                if not dest.exists(): dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(f,dest)
            def fire(label):
                phase=work/label;phase.mkdir()
                cmd=[home/FROZEN.relative_to(ROOT),out/"http"] if label=="http" else [__file__,"child",label,home,phase,out]
                p=subprocess.run([SERVICE,"-I","-B","-X","utf8",*cmd],cwd=ROOT,capture_output=True,timeout=360)
                (out/(label+".log")).write_bytes(p.stdout+p.stderr);return p.returncode
            labels=("http","restart","proposal")
            with ThreadPoolExecutor(3) as pool:codes=dict(zip(labels,pool.map(fire,labels),strict=True))
            if any(codes.values()):raise ValueError(codes)
        save(out/"execution.json",dict(candidate=ref(PKG),registration=registration,started_at=started,ended_at=now(),
             partial=["T-AC02-N specialist-input coverage retained as unproved on current build"],sources=ref(out/"restart.json"),typed=ref(out/"proposal.json"),
             http_checks=read(out/"http/manifest.json")["checks"],raw=[ref(p) for p in sorted(out.rglob("*")) if p.is_file()]))
    except Exception as err:
        save(out/"failure.json",dict(ended=now(),registration=registration,error=str(err)));raise


if __name__=="__main__":
    if sys.argv[1]=="child":
        {"proposal":proposal,"restart":restart}[sys.argv[2]](*(Path(x).resolve() for x in sys.argv[3:]))
    else:run(BASE/"source-acceptance"/sys.argv[1])
