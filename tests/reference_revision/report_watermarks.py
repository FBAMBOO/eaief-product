"""Exercise the packaged report builder against independently delayed, pinned and unavailable mirrors."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from time import time
from zipfile import ZipFile, ZIP_DEFLATED
import json
import sqlite3
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT/"ops"), str(HERE)]
from assess_reference_admission import OUT, ROOT, content, ref, read, write
from report_lifecycle import BASE, INPUT, TABLES, now, pin, snapshot
from scoped_retest import checkpoint

FOLDER = OUT/"report-watermark-010"
TRIAL, ENTRY = "TRIAL-I-REPORT", "ENTRY-I-REPORT"
TEMP = Path(gettempdir())


def backup(source, target):
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True)) as origin, closing(sqlite3.connect(target)) as dest:
        origin.backup(dest)


def count(path, table):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        return db.execute("SELECT count(*) FROM "+table).fetchone()[0]


def batch(home, work, out, first, validator):
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/planning")]
    from adapters.analytics import LocalSource
    from adapters.engineering import EngineeringReports, WatermarkUnavailable
    from capability_fixture import planning_fixture
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import rfc8785

    work.mkdir()
    out.mkdir()
    src=work/"upstream.sqlite"
    fixture=json.loads((BASE/"source.json").read_bytes())
    with closing(sqlite3.connect(src)) as db,db:
        for name,ddl in TABLES.items():
            db.execute("CREATE TABLE "+name+"("+ddl+")")
            db.executemany("INSERT INTO "+name+" VALUES("+",".join("?" for _ in ddl.split(","))+")",fixture[name])
    checkout=work/"git"
    subprocess.run(["git","clone","-q",str(home/"evidence/W08-T02/attempt-003/source-base.bundle"),str(checkout)],check=True)
    commit=subprocess.check_output(["git","-C",checkout,"rev-parse","HEAD"],text=True).strip()
    tenant,task="site_east","report-watermark-010"
    inbox,auth=out/"receiver.sqlite",out/"public-policy.sqlite"
    keys={role:Ed25519PrivateKey.generate() for role in ["ci","release"]}
    start=int(time())
    with closing(sqlite3.connect(auth)) as db,db:
        db.executescript((home/"adapters/engineering/policy.sql").read_text())
        db.executemany("INSERT INTO role_key VALUES(?,?,?)",[(tenant,k,v.public_key().public_bytes_raw()) for k,v in keys.items()])
        db.executemany("INSERT INTO team_access VALUES(?,?,?,?)",[(tenant,"analyst","A",m) for m in ("read","build","publish")])
        db.execute("INSERT INTO report_subscription VALUES(?,?,?,?,?,?,?,?,?)",(tenant,"analyst","A","audit","reference-recipient",str(inbox),start-1,start+1800,11))
    with closing(sqlite3.connect(inbox)) as db,db:
        db.executescript((home/"adapters/engineering/subscription.sql").read_text())
        db.execute("INSERT INTO inbox_identity VALUES('reference-recipient')")
    with planning_fixture(INPUT,TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",work/"plan",task=task,profile_change={"base_commit":commit}) as env:
        plan=env["planner"]; packet=plan.propose(env["context_ref"],"engineering",{}); reference=packet["reference"]
        common=dict(repository=packet["plan"]["repo_ref"],repository_path=checkout,base_commit=commit,teams=["A"])
        def port(sources,policies):
            return EngineeringReports(plan,INPUT,TEMP/"e3q11c/dbt/python.exe",validator,TEMP/"eaief_e2_reportviewer_packages",
                    TEMP/"eaief-e3-rdl-schema-1125",work/"ci",auth,sources=sources,watermark_policies=policies,**common)
        revisions={}; policies={}; stages=[]; commits={}; original=out/"source-00.sqlite";backup(src,original)
        base=LocalSource(tenant,"analyst","sim-a-reader","isolated/"+task,"sqlite",original,snapshot(original))
        revisions["r00"]=base
        for n in range(first,first+5):
            label=f"r{n:02}";mirror=out/(label+"-mirror.sqlite");fixed=out/(label+"-commit.sqlite")
            backup(src,mirror);prior=snapshot(mirror)
            with closing(sqlite3.connect(src)) as db,db:
                db.execute("DELETE FROM work_fact WHERE work_id='late-reference'")
                if n%2: db.execute("INSERT INTO work_fact VALUES('late-reference','e1','2026-10-01','production',3)")
                db.execute("UPDATE work_fact SET units=? WHERE work_id='2026-10-01:e1:w1'",(20+n,))
            committed=now();backup(src,fixed); mark=snapshot(fixed); assert prior!=mark
            revisions[label]=replace(base,database=mirror,watermark=mark)
            rule={"wait_seconds":0.25,"poll_seconds":0.01}
            if n%3==2:rule["snapshot"]=replace(revisions[label],database=fixed)
            policies[label]=rule
            api=port({label:revisions[label]},{label:rule})
            def first_unknown(probe):
                if probe["state"]=="unknown" and not events:
                    events.append(dict(observed=now(),probe=probe))
                    if n%3==1: backup(fixed,mirror)
            events=[]; recovery=None
            if n%3==0:
                try:
                    api.build(reference)
                except WatermarkUnavailable as exc:
                    route=exc.observation
                else:raise AssertionError("Unproven build was accepted")
                assert count(api.ledger,"build")==count(api.ledger,"changes")==count(inbox,"report_delivery")==0
                empty_ledger=out/(label+"-withheld.sqlite");backup(api.ledger,empty_ledger)
                withheld=now();backup(fixed,mirror)
                chosen,recovery=api.resolve_watermark(reference,label)
                assert recovery["state"]=="mirror" and snapshot(chosen.database)==mark
            else:
                chosen,route=api.resolve_watermark(reference,label,on_probe=first_unknown)
                assert snapshot(chosen.database)==mark and route["state"]==("mirror" if n%3==1 else "snapshot")
                withheld=None
            assert route["probes"][0]["watermark"]==prior and route["probes"][0]["state"]=="unknown"
            commits[label]=mark;stages.append(dict(round=n,label=label,committed=committed,prior=prior,watermark=mark,
                       first_unknown=events,route=route,withheld_at=withheld,second_attempt=recovery,finished=now()))
        api=port(revisions,policies);built=api.build(reference)
        receipts=[]; previous=None
        for label in revisions:
            for version,verb in [(label,"deploy")]+([("r00","rollback")] if label!="r00" else []):
                approval=dict(tenant=tenant,team="A",build=built["id"],plan_sha256=packet["digest"],previous=previous,
                         watermark=version,verb=verb,start=start-1,end=start+1800)
                signatures=[key.sign(rfc8785.dumps(approval)) for key in keys.values()]
                image=api.change(reference,approval,*signatures)
                assert api.change(reference,approval,*signatures)==image
                content_read=api.readback(reference,"A",version)
                receipt=api.deliver_subscription(reference,"A",version,"audit")
                assert receipt==api.deliver_subscription(reference,"A",version,"audit")
                rows=built["manifest"]["outputs"][version+"/A"]; assert rows["source_watermark"]==revisions[version].watermark
                receipts.append(dict(at=now(),version=version,verb=verb,approval=approval,signatures=[s.hex() for s in signatures],
                        watermark=rows["source_watermark"],rows=rows["rows"],image=image,sha256=pin(content_read),receipt=receipt))
                previous=image
        backup(api.ledger,out/"release.sqlite")
        with ZipFile(out/"ci.zip","x",ZIP_DEFLATED) as z:
            for fl in built["folder"].rglob("*"):
                if fl.is_file():z.write(fl,fl.relative_to(built["folder"]).as_posix())
        (out/"observations.json").write_text(json.dumps(dict(stages=stages,receipts=receipts,completed=now(),
                 selected=read(built["folder"]/"watermarks.json"),build=built["id"]),indent=2),encoding="utf8")


def run(dest,validator):
    obj=read(FOLDER/(ENTRY+".json")); start=checkpoint(TRIAL,FOLDER,ENTRY)
    dest.mkdir(exist_ok=False);write(dest/"start.json",start)
    with TemporaryDirectory(prefix="eaief-rwm-",ignore_cleanup_errors=True) as tmp:
        base=Path(tmp);home=base/"pkg"
        with ZipFile(ROOT/obj["candidate"]["path"]) as z:
            files=json.loads(z.read("inventory.json"))
            for name,h in files.items():
                target=home/name; raw=z.read(name);assert target.resolve().is_relative_to(home.resolve()) and pin(raw)==h
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
        def one(first):
            out=dest/f"group-{first:02}"
            with (dest/f"group-{first:02}.log").open("xb") as log:
                p=subprocess.run([sys.executable,"-I","-B","-X","utf8",__file__,"--batch",str(home),str(base/f"g{first}"),str(out),str(first),str(validator)],stdout=log,stderr=subprocess.STDOUT,timeout=1000)
            if p.returncode:raise RuntimeError("Native report group stopped: "+str(out))
        with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(one,range(1,31,5)))
    finish=checkpoint(TRIAL,FOLDER,ENTRY);assert start["receipt"]==finish["receipt"]
    write(dest/"finish.json",finish)
    grant=obj["grant"]
    fields={key:grant[key] for key in ("environment","tenant","account","operation","oracle")}
    used=dict(groups=6,source_watermarks=30,withheld_builds=10,subsequent_retries=10,
              physical_deliveries=66,rollbacks=30,external_connections=0,paid_calls=0)
    w=write(dest/"execution-permit.json",dict(**fields,start=start,finish=finish,consumption=used,
            authority=ref(FOLDER/(ENTRY+"-authorization.json"))))
    files=[ref(p) for p in sorted(dest.glob("group-*/*")) if p.is_file()]
    raw=write(dest/"native.json",dict(results=files,source=ref(BASE/"source.json"),candidate=obj["candidate"],executor="Codex /root/formalchange"))
    print(write(dest/(TRIAL+".json"),dict(node=TRIAL,producer="Codex /root/formalchange",data_origin="SYNTHETIC",environment="ISOLATED_REFERENCE",
             candidate=obj["candidate"],dataset_manifest=obj["dataset_manifest"],operations=obj["operations"],execution_permit=w,native=raw)))

if __name__=="__main__":
    if sys.argv[1]=="--batch":
        batch(*(Path(x).resolve() for x in sys.argv[2:5]),int(sys.argv[5]),Path(sys.argv[6]).resolve())
    else:run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())

