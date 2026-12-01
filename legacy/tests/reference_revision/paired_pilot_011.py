"""Run the pre-admitted tenant and source qualifications on the same native reference services."""
from contextlib import closing, ExitStack
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import mkdtemp
from time import sleep
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
REV = ROOT / "evidence/reference-revision/20261130"
AUTH = REV / "admission/paired-service-011"
OUT = AUTH / "run-001"
TENANTS = ("site_east", "site_west")
KINDS = ("IDENTITY", "SOURCE")
sys.path[:0] = [str(Path(__file__).parent), str(ROOT / "ops")]
from scoped_retest import checkpoint
from assess_reference_admission import read, ref, write


def now():
    return datetime.now(timezone.utc).isoformat()


def capture_phase():
    return {kind: checkpoint("TRIAL-I-" + kind, AUTH, "ENTRY-I-" + kind) for kind in KINDS}


def main():
    start = capture_phase()
    OUT.mkdir(exist_ok=False)
    write(OUT / "start.json", start)
    work = Path(mkdtemp(prefix="paired-service-011-")).resolve()
    app = work / "app"
    local = work / "source"
    local.mkdir()
    candidate = read(AUTH / "ENTRY-I-SOURCE.json")["candidate"]
    assert ref(ROOT / candidate["path"]) == candidate
    with ZipFile(ROOT / candidate["path"]) as arc:
        for name, pin in json.loads(arc.read("inventory.json")).items():
            f = (app/name).resolve()
            raw = arc.read(name)
            assert f.is_relative_to(app) and sha256(raw).hexdigest() == pin
            f.parent.mkdir(exist_ok=True, parents=True)
            f.write_bytes(raw)
    sys.path.insert(0, str(app / "integrations/20261130/analysis-workspace"))
    import workspace as w
    a = w.analysis
    a.INPUTS = ROOT / ".runtime/verified"
    from adapters.source.class_2 import open_source
    from adapters.source.scoped import SourceLedger, Unavailable
    os.environ["PATH"] = str(a.PG) + os.pathsep + os.environ["PATH"]
    fixture = read(Path(__file__).with_name("pilot-fixture.json"))
    cal = fixture["calendar"]
    native = a.NativeKnowledge(local, tenants=TENANTS)
    stream = SourceLedger(local/"stream.sqlite", authoritative_deletion_scope="S02")
    records = local/"catalog.sqlite"
    with closing(sqlite3.connect(records)) as db, db:
        db.execute("CREATE TABLE native_record(tenant,object_id,revision INTEGER,principal,body BLOB,PRIMARY KEY(tenant,object_id,revision,principal))")
    limits = read(AUTH / "custodian-authorization.json")["limits"]
    counts = {"catalog":0,"CAP-01":0,"CAP-02":0}
    ceilings = {"catalog":limits["max_open_discover_search_health_fetch_calls"],
                "CAP-01":limits["max_knowledge_requests"],"CAP-02":limits["max_metric_requests"]}
    grants = {kind:read(AUTH / ("ENTRY-I-" + kind + "-authorization.json"))["grant"] for kind in KINDS}

    def call(group, label, func):
        assert counts[group] < ceilings[group] and all(g["from"] <= now() < g["until"] for g in grants.values())
        counts[group] += 1
        record = dict(label=label, group=group, begin=now(), cluster=system_id)
        try:
            record["value"] = func()
        except (Unavailable, PermissionError, ValueError) as exc:
            record["refused"] = type(exc).__name__
            record["reason"] = str(exc)
        record["end"] = now()
        with (OUT / "measurements.jsonl").open("a", encoding="utf8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def add_claim(tenant, key, body, field, end, version=1):
        row = a.claim(body, version, version, end=end, field=field)
        del row["known_until"]
        return a.publish(admin, tenant, "file", key, row)

    facts, bindings, readers, relations, ports, catalogs = {}, {}, {}, {}, {}, {}
    meta = {}
    with a.provision(app, a.INPUTS, a.PG, local, mappings={"permit":"adapter","claim":"relation"}) as (clients, admin, observer, _), ExitStack() as stack:
        system_id = str(observer.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0])
        policy = dict(scopes=["assets:read"], min_revision=1, record_store=records.name)
        def pg_state():
            return observer.execute("SELECT tenant,source_key,entity_id,revision,source_digest,authorized FROM eaief_catalog.source_evidence ORDER BY tenant,entity_id,revision").fetchall()
        def grant_port(tenant, epoch):
            body = dict(actor="analyst", epoch=epoch, class_id="S02", scope="S02", ledger=stream.path.name, policy=policy)
            add_claim(tenant, "@adapter/analyst", body, "permit", 2**53-1, epoch)
            catalogs[tenant].capture("@adapter/analyst", epoch)
            stream.grant(tenant, "analyst", epoch, "S02", True)

        for t in TENANTS:
            reg, store, source_refs = clients[t]
            cat = catalogs[t] = a.Catalog(store, reg, source_refs["file"])
            rel = relations[t] = a.Relations({"file":cat}, local/(t+"-links.sqlite"), "none", None)
            stack.callback(rel.close)
            file = facts[t] = local/(t+"-facts.sqlite")
            with closing(sqlite3.connect(file)) as db, db:
                for table, cols in w.SHAPE.items():
                    db.execute("CREATE TABLE "+table+" ("+",".join(cols)+")")
                    rows = [list(x) for x in fixture[table]]
                    if t == "site_west" and table == "work_fact":
                        for x in rows:
                            if x[-2] == "production":
                                x[-1] += 1
                    db.executemany("INSERT INTO "+table+" VALUES ("+",".join("?" for _ in cols)+")", rows)
            bind = bindings[t] = dict(profile=w.period_binding(file,cal["months"],cal["cutoff"]), watermark=a.snapshot(file))
            metric = dict(**a.QUALIFIERS, identity={"namespace":"source-local","id":"SIM-metric"}, value=dict(bind["profile"],watermark=bind["watermark"]))
            add_claim(t, "metric-catalog", metric, "claim", 40)
            rel.observe("file","metric-catalog",1)
            stream.declare_deletion_coverage(t, 0)
            grant_port(t, 1)
            ports[t] = open_source(cat,local)
            descriptors = {"productivity":("Productivity", bind["watermark"])}
            readers[t] = native.service(a.INPUTS, "reader", t)
            for key,body in fixture["rules"].items():
                content = dict(body)
                if t == "site_west":
                    content["statement"] = "West " + content["statement"]
                m,raw,val,approval = native.content(t,key,1,text=a.encoded(content).decode())
                native.service(a.INPUTS,"author",t).feedback(m,raw)
                for role,rev,state,proof in (("verifier",2,"verified",val),("business_approver",3,"accepted",approval),("publisher",4,"active",None)):
                    native.service(a.INPUTS,role,t).transition(key,1,rev,state,proof_ref=proof)
                descriptors[key] = (content["department"], sha256(raw).hexdigest())
            for key,(owner,pin) in descriptors.items():
                obj = dict(asset_id=key,published_revision=1,owner=owner,parents=[t+"/"+key+"/"+pin],locator=f"catalog://{key}@1")
                buf = json.dumps(obj,sort_keys=True).encode()
                with closing(sqlite3.connect(records)) as db, db:
                    db.execute("INSERT INTO native_record VALUES(?,?,?,?,?)",(t,key,1,"analyst",buf))
                stream.event(t,key,1,dict(native_sha256=sha256(buf).hexdigest()),acl=["analyst"])
            meta[t] = dict(facts=str(file),binding=bind,session=rel.session,documents=descriptors)
        write(OUT/"source-before.json",dict(cluster=system_id, pid=os.getpid(),local=str(local),snapshot=pg_state(),source=meta))
        def open_catalog(tenant, op, arg=None):
            return ports[tenant].call("search",needle=arg) if op=="search" else ports[tenant].call(op,arg)
        archive=local/"operator-only"/"execution-evidence.sqlite"
        def metric(tenant,file,bind,months=None):
            return w.query_periods(file,bind,months or cal["months"],cal["cutoff"],authorization=relations[tenant],
                                   evidence_store=archive)
        def rules(t, day):
            return a.answer_rules(readers[t],[(k,1) for k in fixture["rules"]],a.SCOPE,department="Claims",term="register",as_of=day)
        east,west = TENANTS
        for t in TENANTS:
            for op,args in (("health",[None]),("discover",[None]),("search",["Productivity","Claims","Finance","Nonexistent"]),("fetch",list(meta[t]["documents"]))):
                for arg in args:
                    call("catalog",t+"/"+op+"/"+str(arg),lambda:open_catalog(t,op,arg))
            for date in fixture["queries"]["rules_as_of"]:
                call("CAP-01",t+"/"+date,lambda:rules(t,date))
        for label,actor,file,bind,months in [
            ("authorized",east,facts[east],bindings[east],None),
            ("wrong-source",east,facts[west],bindings[east],None),
            ("west-actor",west,facts[east],bindings[east],None),
            ("wrong-period",east,facts[east],bindings[east],["2028-01","2028-03"]),
            ("wrong-watermark",east,facts[east],dict(bindings[east],watermark="0"*64),None)]:
            call("CAP-02",label,lambda:metric(actor,file,bind,months))
        stream.declare_deletion_coverage(east,None)
        for t,op,arg in [(east,"health",None),(east,"search","Claims"),(east,"discover",None),(west,"health",None),(west,"search","Claims")]:
            call("catalog",t+"/coverage/"+op,lambda:open_catalog(t,op,arg))
        admin.execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant=%s AND entity_id='metric-catalog'",(east,))
        stream.grant(east,"analyst",2,"S02",False)
        with closing(sqlite3.connect(native.auth)) as db, db:
            db.execute("UPDATE principals SET enabled=0 WHERE tenant=? AND role='reader'",(east,))
        call("CAP-02","east/revoked",lambda:metric(east,facts[east],bindings[east]))
        call("catalog","east/revoked",lambda:open_catalog(east,"discover"))
        call("CAP-01","east/revoked",lambda:rules(east,"2028-03-01"))
        call("CAP-01","west/remains-live",lambda:rules(west,"2028-03-01"))
        end = capture_phase()
        write(OUT/"end.json",end)
        write(OUT/"source-after.json",dict(cluster=system_id,pid=os.getpid(),snapshot=pg_state(),counts=counts,
              remaining_watermarks={t:a.snapshot(f) for t,f in facts.items()}))
        for file in (records,stream.path,native.auth,native.state,*facts.values()):
            with closing(sqlite3.connect(file.as_uri()+"?mode=ro",uri=True)) as original, closing(sqlite3.connect(OUT/file.name)) as backup:
                original.backup(backup)
        evidence={f.name:ref(f) for f in sorted(OUT.iterdir()) if f.is_file()}
        for kind in KINDS:
            node="TRIAL-I-"+kind
            g=grants[kind]
            audit={k:g[k] for k in ("environment","tenant","account","operation","oracle")}
            permit=write(OUT/(node+"-permit.json"),dict(**audit,start=start[kind],finish=end[kind],authority=ref(AUTH/("ENTRY-I-"+kind+"-authorization.json"))))
            write(OUT/(node+".json"),dict(node=node,producer="Codex /root/reftrial",environment=g["environment"],candidate=candidate,
                  dataset_manifest=ref(AUTH/"asset-design.json"),data_origin="SYNTHETIC",operations=g["operation"],execution_permit=permit,
                  evidence=evidence,scope="The one live named PostgreSQL source and its persistent paired CAP01/CAP02 authorities."))
        write(OUT/"live.json",dict(cluster=system_id,pid=os.getpid(),native_path=str(local),at=now(),state="awaiting reviewed qualification and distinct F3 permit"))
        # Restore only this asset's native grants, and only in the independently authorized phase.
        def rearm():
            m=bindings[east]
            body=dict(**a.QUALIFIERS,identity={"namespace":"source-local","id":"SIM-metric"},value=dict(m["profile"],watermark=m["watermark"]))
            add_claim(east,"metric-catalog",body,"claim",40,2)
            relations[east].observe("file","metric-catalog",2)
            grant_port(east,3)
            with closing(sqlite3.connect(stream.path)) as db:
                head=db.execute("SELECT max(seq) FROM events WHERE tenant=?",(east,)).fetchone()[0]
            stream.declare_deletion_coverage(east,head)
            with closing(sqlite3.connect(native.auth)) as db,db:
                db.execute("UPDATE principals SET enabled=1 WHERE tenant=? AND role='reader'",(east,))

        from paired_service_011 import run_f3, request_ready
        handled=set()
        while not (OUT/"release-session").is_file() and all(now()<g["until"] for g in grants.values()):
            request=request_ready(OUT,handled)
            if request:
                try:
                    run_f3(AUTH,OUT,request,system_id,candidate,meta,local,facts,bindings,rearm,pg_state,metric,rules,
                           open_catalog,fixture,a,archive,app/"integrations/20261130/analysis-workspace/workspace.py")
                except (ValueError,PermissionError,AssertionError,OSError) as exc:
                    write(OUT/("refused-"+request["sha256"]+".json"),dict(at=now(),reason=str(exc),request=request))
                if (OUT/"f3"/"started.json").is_file():
                    break
            sleep(2)
        write(OUT/"released.json",dict(cluster=system_id,pid=os.getpid(),at=now()))


if __name__ == "__main__":
    main()
