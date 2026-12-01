"""Provision ordinary reference services, observe their source records and expose trusted native instances."""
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
def metadata(home,work,temp,out,questions):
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
        ports={};servers={};token=secrets.token_urlsafe()
        def request(active,version,route):
            with closing(HTTPConnection("127.0.0.1",ports[active],timeout=15)) as conn:
                conn.request("GET","/metadata/"+route,headers={"Authorization":"Bearer "+token,"EAIEF-Adapter-Version":version})
                response=conn.getresponse();page=json.loads(response.read());page.pop("cursor",None)
                return {"http":response.status,"headers":dict(response.getheaders()),"body":page}
        for version in ("1.0","2.0"):
            desc=dict(descriptor("catalog","source-steward",1,True),contract_version=version)
            service=MetadataAccess(open_source(cat,work),cat.registry._check,[desc],token)
            ports[version]=stack.enter_context(serve(service,stream_seconds=1));servers[version]=service
        def observe(q):
            v=q["fixture"]["active_version"];raw=request(v,v,"handshake")
            assert raw["http"]==200 and raw["body"]["version"]==v
            return dict(fact={k:raw["body"][k] for k in ("version","scope","mode")},readback=raw)
        def assemble(q):
            port=servers[q["fixture"]["active_version"]]
            args=dict(versions=q["fixture"].get("versions",["1.0","2.0"]))
            target=["metadata_page",str(port.source.root.resolve()),port.source.class_id,port.source.catalog.ref,port.by_version]
            return dict(operation="metadata_page",port=port,port_name="metadata_access",args=args,target=target,
                        invoke=lambda service,ref:service.metadata_page(ref,token,args["versions"]))
        yield observe,assemble,dict(kind="MetadataAccess handshake/read",registered=list(servers))



@contextmanager
def catalog(home,work,temp,out,questions):
    from eaief.catalog import Catalog
    from eaief.relations import Relations
    from source_fixture import claim,provision,publish
    pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    terms=dict(name="Cobalt",unit="points",grain="quarter",domain="Quality")
    with provision(home,home/".runtime/verified",pg,work,mappings={"claim":"relation"}) as (clients,admin,observer,_),ExitStack() as stack:
        registry,store,refs=clients["site_east"];ports={k:Catalog(store,registry,refs[k]) for k in ("file","sql")}
        def shape(q):
            f=q["fixture"]; mode=f["relation"]
            return (mode,*f.get("amounts",[17,17 if mode=="mirror" else 23]))
        objects={}
        for idx,(mode,left,right) in enumerate(sorted({shape(q) for q in questions})):
            entity="register-"+str(70+idx)
            rel=Relations(ports,work/(entity+".sqlite"),"none");stack.callback(rel.close)
            item=dict(**terms,identity=dict(namespace="calibration",id="session-"+str(10+idx)),value=left,aggregation_sql="SUM(points)")
            for system in ("file","sql"):
                if system=="sql":
                    item=(dict(item,origin=dict(source="file",entity=entity,sha256=first),value=right) if mode=="mirror" else
                          dict(item,identity=dict(namespace="independent",id="other"),value=right))
                native=claim(item,1,1,field="claim",end=40);del native["known_until"]
                digest=publish(admin,"site_east",system,entity,native);rel.observe(system,entity,1)
                if system=="file":first=digest
            objects[(mode,left,right)]=(rel,entity)
        def observe(q):
            _,entity=objects[shape(q)]
            reads={s:p.resolve(entity,"relation",8,20) for s,p in ports.items()}
            assert all(r["status"]=="fact" for r in reads.values())
            field={s:dict(amount=r["value"]["value"],identity=r["value"]["identity"],origin=r["value"].get("origin"),
                          evidence_digest=r["evidence"]["sha256"]) for s,r in reads.items()}
            return dict(fact=field,readback=reads)
        def assemble(q):
            port,_=objects[shape(q)];args=dict(use=q["id"],**terms,as_of=8,known_at=20)
            file=next(p for _,name,p in port.db.execute("PRAGMA database_list") if name=="main")
            target=["relation",port.namespace,str(Path(file).resolve())]
            return dict(operation="relation",port_name="relation_service",port=port,args=args,target=target,
                        invoke=lambda service,ref:service.relation(ref,args))
        yield observe,assemble,dict(kind="Catalog.resolve and Relations.evaluate",registered=len(objects))



@contextmanager
def engineering(home,work,temp,out,questions,validator):
    import reconcile as fixture
    from adapters.engineering import EngineeringReports
    from capability_fixture import planning_fixture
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
            selected=[role for role,present in (("ci",q["fixture"].get("ci_approval",True)),("release",q["fixture"]["release_approval"])) if present]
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
        def assemble(q):
            folder=work/q["id"]
            def copy(src,dst):
                return shutil.copy2(src,dst) if Path(src).name.endswith((".sqlite","-wal","-shm")) else os.link(src,dst)
            shutil.copytree(template,folder,copy_function=copy);api=port(folder)
            def state():
                with closing(sqlite3.connect(api.ledger.as_uri()+"?mode=ro",uri=True)) as db:
                    return dict(active=db.execute("SELECT tenant,team,id FROM active ORDER BY tenant,team").fetchall(),
                                changes=db.execute("SELECT seq,tenant,team,prior,next,verb FROM changes ORDER BY seq").fetchall())
            def backup():
                file=out/(q["id"]+"-release.sqlite")
                with closing(sqlite3.connect(api.ledger.as_uri()+"?mode=ro",uri=True)) as src,closing(sqlite3.connect(file)) as dst:
                    src.backup(dst)
                return dict(name=file.name,sha256=h(file.read_bytes()))
            target=["report_release",str(api.ledger.resolve()),str(api.authority.resolve()),str(api.checkout.resolve()),api.repo,api.base]
            ci=signatures["ci"] if q["fixture"].get("ci_approval",True) else None
            release=signatures["release"] if q["fixture"]["release_approval"] else None
            return dict(operation="report_release",port_name="report_service",port=api,target=target,args=dict(plan_ref=reference,request=req),
                        invoke=lambda service,ref:service.report_release(ref,reference,req,ci,release),state=state,backup=backup)
        yield observe,assemble,dict(kind="EngineeringReports.build/release_readiness/change/readback",base_commit=commit,build=build["id"],
                                    build_manifest=dict(name="build-manifest.json",sha256=h((out/"build-manifest.json").read_bytes())),
                                    verified=dict(name="verified.json",sha256=h((out/"verified.json").read_bytes())))
