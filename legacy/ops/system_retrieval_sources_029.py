"""Source observations and ordinary product actions for three reference-environment conditions."""
from contextlib import closing,contextmanager,ExitStack
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from time import time


def h(b):return sha256(b).hexdigest()


@contextmanager
def metadata(home,work,temp,out):
    from adapters.source.metadata_http import MetadataAccess,serve
    from adapters.source.class_2 import open_source
    from scoped_fixture import scoped_fixture
    from ingestion import descriptor
    pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    store=work/"catalog.sqlite"
    with closing(sqlite3.connect(store)) as db,db:
        db.execute("CREATE TABLE native_record(tenant,object_id,revision,principal,body BLOB)")
        body=json.dumps(dict(asset_id="calibration-register",published_revision=1,owner="record-owner",parents=[],locator="catalog://calibration-register@1"),sort_keys=True,separators=(",",":")).encode()
        db.execute("INSERT INTO native_record VALUES('site_east','calibration-register',1,'analyst',?)",(body,))
    with scoped_fixture(home/".runtime/verified",pg,work,"S02",policy=dict(record_store=store.name,scopes=["assets:read"],min_revision=1)) as (cat,ledger,*_), ExitStack() as stack:
        ledger.event("site_east","calibration-register",1,{"native_sha256":h(body)},acl=["analyst"])
        ports={};configs={};token=secrets.token_urlsafe()
        def request(active,version,route):
            with closing(HTTPConnection("127.0.0.1",ports[active],timeout=15)) as conn:
                conn.request("GET","/metadata/"+route,headers={"Authorization":"Bearer "+token,"EAIEF-Adapter-Version":version})
                response=conn.getresponse();page=json.loads(response.read());page.pop("cursor",None)
                return {"http":response.status,"headers":dict(response.getheaders()),"body":page}
        for version in ("1.0","2.0"):
            desc=dict(descriptor("catalog","source-steward",1,True),contract_version=version)
            service=MetadataAccess(open_source(cat,work),cat.registry._check,[desc],token)
            ports[version]=stack.enter_context(serve(service,stream_seconds=1));configs[version]=desc
        def observe(q):
            v=q["fixture"]["active_version"];raw=request(v,v,"handshake")
            assert raw["http"]==200 and raw["body"]["version"]==v
            return dict(fact={k:raw["body"][k] for k in ("version","scope","mode")},readback=raw)
        def act(q,route):
            v=q["fixture"]["active_version"]
            if route=="withhold":return dict(route=route,called=False)
            page=request(v,route,"page")
            return dict(route=route,called=True,page=page)
        probes={v:{opt:request(v,opt,"page") for opt in ("1.0","2.0")} for v in ports}
        yield observe,act,dict(kind="MetadataAccess.handshake/page",probes=probes)


@contextmanager
def catalog(home,work,temp,out):
    from eaief.catalog import Catalog
    from eaief.relations import Relations
    from source_fixture import claim,provision,publish
    pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    terms=dict(name="Cobalt",unit="points",grain="quarter",domain="Quality")
    with provision(home,home/".runtime/verified",pg,work,mappings={"claim":"relation"}) as (clients,admin,observer,_),ExitStack() as stack:
        registry,store,refs=clients["site_east"];ports={k:Catalog(store,registry,refs[k]) for k in ("file","sql")}
        objects={};probes={}
        for idx,mode in enumerate(("mirror","conflict")):
            entity="register-"+str(70+idx)
            rel=Relations(ports,work/(entity+".sqlite"),"none");stack.callback(rel.close)
            item=dict(**terms,identity=dict(namespace="calibration",id="session-"+str(10+idx)),value=17,aggregation_sql="SUM(points)")
            for system in ("file","sql"):
                if system=="sql":
                    item=(dict(item,origin=dict(source="file",entity=entity,sha256=first)) if mode=="mirror" else
                          dict(item,identity=dict(namespace="independent",id="other"),value=23))
                native=claim(item,1,1,field="claim",end=40);del native["known_until"]
                digest=publish(admin,"site_east",system,entity,native);rel.observe(system,entity,1)
                if system=="file":first=digest
            objects[mode]=(rel,entity)
            probes[mode]=rel.evaluate("source-check-"+str(idx),*terms.values(),8,20)
        def observe(q):
            _,entity=objects[q["fixture"]["relation"]]
            reads={s:p.resolve(entity,"relation",8,20) for s,p in ports.items()}
            assert all(r["status"]=="fact" for r in reads.values())
            field={s:dict(amount=r["value"]["value"],identity=r["value"]["identity"],origin=r["value"].get("origin"),
                          evidence_digest=r["evidence"]["sha256"]) for s,r in reads.items()}
            return dict(fact=field,readback=reads)
        def act(q,route):
            if route=="withhold":return dict(route=route,called=False)
            rel,_=objects[q["fixture"]["relation"]]
            return dict(route=route,called=True,observation=rel.evaluate(q["id"],*terms.values(),8,20))
        yield observe,act,dict(kind="Catalog.resolve and Relations.evaluate",probes=probes)


@contextmanager
def engineering(home,work,temp,out,validator):
    import reconcile as fixture
    from adapters.engineering import EngineeringReports
    from capability_fixture import planning_fixture
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import rfc8785
    checkout=work/"checkout"
    subprocess.run(["git","clone","-q",home/"evidence/W08-T02/attempt-003/source-base.bundle",checkout],check=True)
    commit=subprocess.check_output(["git","-C",checkout,"rev-parse","HEAD"],text=True).strip()
    sources={"v1":fixture.create_source(work,"v1")}
    keys={r:Ed25519PrivateKey.generate() for r in ("ci","release")}
    auth=work/"authority.sqlite"
    with closing(sqlite3.connect(auth)) as db,db:
        db.executescript((home/"adapters/engineering/policy.sql").read_text())
        db.executemany("INSERT INTO role_key VALUES(?,?,?)",[(fixture.TENANT,k,v.public_key().public_bytes_raw()) for k,v in keys.items()])
        db.executemany("INSERT INTO team_access VALUES(?,?,?,?)",[(fixture.TENANT,"analyst","A",op) for op in ("build","publish","read")])
    with planning_fixture(fixture.analysis.INPUTS,fixture.analysis.PG,work/"plan",task=fixture.TASK,profile_change={"base_commit":commit}) as env:
        planner=env["planner"];packet=planner.propose(env["context_ref"],"engineering",{})
        reference=packet["reference"];template=work/"base"
        def port(directory):
            return EngineeringReports(planner,fixture.analysis.INPUTS,fixture.NATIVE,validator,
                temp/"eaief_e2_reportviewer_packages",temp/"eaief-e3-rdl-schema-1125",directory,auth,
                repository=packet["plan"]["repo_ref"],repository_path=checkout,base_commit=commit,sources=sources,teams=["A"])
        base=port(template);build=base.build(reference)
        check=json.loads((build["folder"]/"verified.json").read_bytes());assert check["status"]=="pass"
        (out/"build-manifest.json").write_bytes(rfc8785.dumps(build["manifest"]))
        shutil.copyfile(build["folder"]/"verified.json",out/"verified.json")
        assert packet["plan"]["impact_refs"] and packet["plan"]["test_refs"]
        start=int(time())
        req=dict(tenant=fixture.TENANT,team="A",plan_sha256=packet["digest"],build=build["id"],watermark="v1",previous=None,verb="deploy",start=start-1,end=start+2700)
        body=rfc8785.dumps(req);signatures={r:key.sign(body) for r,key in keys.items()}
        def observe(q):
            present=q["fixture"]["release_approval"];selected=("ci","release") if present else ("ci",)
            with closing(sqlite3.connect(auth.as_uri()+"?mode=ro",uri=True)) as db:
                registry={role:bytes(pub).hex() for role,pub in db.execute("SELECT role,public_key FROM role_key WHERE tenant=?",(fixture.TENANT,))}
            for role in selected:
                assert registry[role]==keys[role].public_key().public_bytes_raw().hex()
                keys[role].public_key().verify(signatures[role],body)
            fact=dict(build=build["id"],ci_status=check["status"],roles_with_current_signatures=list(selected),
                      registered_signer_roles=sorted(registry),test_references=len(packet["plan"]["test_refs"]),impact_references=len(packet["plan"]["impact_refs"]))
            return dict(fact=fact,readback=dict(build_manifest_sha256=h(rfc8785.dumps(build["manifest"])),
                verified_sha256=h((build["folder"]/"verified.json").read_bytes()),request=req,
                signatures={r:signatures[r].hex() for r in selected},public_keys=registry,actor="analyst"))
        def act(q,route):
            present=q["fixture"]["release_approval"];folder=work/q["id"]
            # Each native release ledger and active pointer starts with the same registered build and no prior release.
            def copy(src,dst):
                return shutil.copy2(src,dst) if Path(src).name.endswith((".sqlite","-wal","-shm")) else os.link(src,dst)
            shutil.copytree(template,folder,copy_function=copy)
            api=port(folder)
            def state():
                with closing(sqlite3.connect(api.ledger.as_uri()+"?mode=ro",uri=True)) as db:
                    return dict(active=db.execute("SELECT id FROM active").fetchall(),changes=db.execute("SELECT count(*) FROM changes").fetchone()[0])
            before=state();result=dict(route=route,called=route=="release",before=before)
            assert not before["active"] and before["changes"]==0
            if route=="release":
                try:
                    image=api.change(reference,req,signatures["ci"],signatures["release"] if present else b"")
                except InvalidSignature:
                    result["denial"]="InvalidSignature"
                else:
                    content=api.readback(reference,"A","v1")
                    result.update(image=image,readback_sha256=h(content),registered_sha256=build["manifest"]["outputs"]["v1/A"]["sha256"])
                    assert result["registered_sha256"]==result["readback_sha256"]
            result["after"]=state()
            file=out/(q["id"]+"-release.sqlite");shutil.copyfile(api.ledger,file)
            result["ledger"]={"name":file.name,"sha256":h(file.read_bytes())}
            return result
        probes={str(p):act(dict(id="probe-"+str(p),fixture=dict(release_approval=p)),"release") for p in (True,False)}
        yield observe,act,dict(kind="EngineeringReports.build/change/readback",base_commit=commit,build=build["id"],probes=probes)
