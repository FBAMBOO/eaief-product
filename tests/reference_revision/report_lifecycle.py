"""Reproduce thirty actual reference watermarks, signed release and rollback deliveries on the sealed build."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from time import time
from zipfile import ZipFile, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[2]
TEMP=Path(gettempdir())
INPUT=ROOT/".runtime/verified"
BASE=INPUT/"E3/integration/evidence-report-q11/v1"
RUN=ROOT/"evidence/reference-revision/20261130"
CANDIDATE=Path(os.environ.get("EAIEF_REPORT_REFERENCE_BUILD",RUN/"reference-product-002/EAIEF-REF.zip")).resolve()
TABLES={"work_fact":"work_id TEXT,employee_id TEXT,work_date TEXT,work_mode TEXT,units INTEGER",
        "time_fact":"time_id TEXT,employee_id TEXT,work_date TEXT,work_mode TEXT,hours REAL",
        "employee_dim":"employee_id TEXT,team TEXT,valid_from TEXT,valid_until TEXT"}


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path,doc):
    with path.open("x",encoding="utf8") as stream:
        json.dump(doc,stream,indent=2)
        stream.write("\n")


def pin(raw):
    return sha256(raw).hexdigest()


def snapshot(path):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as conn:
        rows={name:conn.execute("SELECT * FROM "+name+" ORDER BY rowid").fetchall() for name in TABLES}
    return pin(json.dumps(rows,sort_keys=True,separators=(",",":"),allow_nan=False).encode())


def batch(home,work,out,first,validator):
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/planning")]
    from adapters.analytics import LocalSource
    from adapters.engineering import EngineeringReports
    from capability_fixture import planning_fixture
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import rfc8785
    task="reference-report-subscription"
    tenant="site_east"
    revisions={}
    source=work/"source.sqlite"
    rows=json.loads((BASE/"source.json").read_bytes())
    with closing(sqlite3.connect(source)) as db,db:
        for name,ddl in TABLES.items():
            db.execute("CREATE TABLE "+name+"("+ddl+")")
            db.executemany("INSERT INTO "+name+" VALUES("+",".join("?" for _ in ddl.split(","))+")",rows[name])
    stages=[]
    prior=None
    for n in [0,*range(first,first+5)]:
        label=f"round-{n:02}"
        mark=work/(label+".sqlite")
        with closing(sqlite3.connect(source)) as conn:
            with conn:
                deleted=conn.execute("DELETE FROM work_fact WHERE work_id='late-reference'").rowcount
                if n%2:
                    conn.execute("INSERT INTO work_fact VALUES('late-reference','e1','2026-10-01','production',3)")
                conn.execute("UPDATE work_fact SET units=? WHERE work_id='2026-10-01:e1:w1'",(20+n,))
            commit=now()
            watermark=snapshot(source)
            stale=prior is not None and snapshot(prior)!=watermark
            with closing(sqlite3.connect(mark)) as mirror:conn.backup(mirror)
            copied=now()
        observed=snapshot(mark)
        assert observed==watermark and (not n or stale)
        revisions[label]=LocalSource(tenant,"analyst","sim-a-reader","isolated/"+task,"sqlite",mark,watermark)
        stages.append(dict(round=n,commit=commit,mirror_backup_finished=copied,queryable=now(),watermark=watermark,
                           prior_mirror_state="unknown for this commit; held" if stale else "initial",
                           deleted_late_rows=deleted,inserted_late_rows=n%2,correction_units=n))
        prior=mark
    checkout=work/"checkout"
    subprocess.run(["git","clone","-q",str(home/"evidence/W08-T02/attempt-003/source-base.bundle"),str(checkout)],check=True)
    commit=subprocess.check_output(["git","-C",str(checkout),"rev-parse","HEAD"],text=True).strip()
    authority=work/"authority.sqlite"
    inbox=out/"recipient.sqlite"
    with closing(sqlite3.connect(inbox)) as db,db:
        db.executescript((home/"adapters/engineering/subscription.sql").read_text())
        db.execute("INSERT INTO inbox_identity VALUES('reference-recipient')")
    keys={k:Ed25519PrivateKey.generate() for k in ("ci","release")}
    start=int(time())
    with closing(sqlite3.connect(authority)) as db,db:
        db.executescript((home/"adapters/engineering/policy.sql").read_text())
        db.executemany("INSERT INTO role_key VALUES(?,?,?)",[(tenant,k,v.public_key().public_bytes_raw()) for k,v in keys.items()])
        db.executemany("INSERT INTO team_access VALUES(?,?,?,?)",[(tenant,"analyst","A",m) for m in ("read","build","publish")])
        db.execute("INSERT INTO report_subscription VALUES(?,?,?,?,?,?,?,?,?)",(tenant,"analyst","A","audit","reference-recipient",
                   str(inbox),start-1,start+900,11))
    with planning_fixture(INPUT,TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",work/"plan",task=task,profile_change={"base_commit":commit}) as env:
        planner=env["planner"];packet=planner.propose(env["context_ref"],"engineering",{});reference=packet["reference"]
        api=EngineeringReports(planner,INPUT,TEMP/"e3q11c/dbt/python.exe",validator,TEMP/"eaief_e2_reportviewer_packages",
            TEMP/"eaief-e3-rdl-schema-1125",work/"ci",authority,repository=packet["plan"]["repo_ref"],repository_path=checkout,
            base_commit=commit,sources=revisions,teams=["A"])
        build=api.build(reference)
        verified=now()
        delivery=[]
        for stage in stages:
            n=stage["round"];label=f"round-{n:02}"
            for ver,verb in [(label,"deploy")]+([("round-00","rollback")] if n else []):
                previous=delivery[-1]["image"] if delivery else None
                req=dict(tenant=tenant,team="A",build=build["id"],plan_sha256=packet["digest"],previous=previous,
                         watermark=ver,verb=verb,start=start-1,end=start+900)
                args=(reference,req,*(k.sign(rfc8785.dumps(req)) for k in keys.values()))
                image=api.change(*args)
                published=now()
                assert image==api.change(*args)
                original=api.readback(reference,"A",ver)
                receipt=api.deliver_subscription(reference,"A",ver,"audit")
                assert api.deliver_subscription(reference,"A",ver,"audit")==receipt
                observed=json.loads(subprocess.check_output([sys.executable,"-I","-B",str(ROOT/"tests/reference_revision/subscriptions.py"),
                                                            "--receive",str(inbox)]))
                assert len(observed)==len(delivery)+1 and observed[-1]["image"]==image and observed[-1]["sha256"]==pin(original)
                output=build["manifest"]["outputs"][ver+"/A"]
                expected=800+(n+3*(n%2) if ver!="round-00" else 0)
                assert output["rows"]==[["2026-10",expected],["2026-11",350]] and receipt["sha256"]==output["sha256"]
                delivery.append(dict(round=n,verb=verb,image=image,published=published,received=now(),native=observed[-1],
                                registered=receipt,rows=output["rows"],watermark=output["source_watermark"]))
        with ZipFile(out/"native.zip","x",ZIP_DEFLATED) as raw:
            raw.write(api.ledger,"release-journal.sqlite")
            raw.write(authority,"public-role-authority.sqlite")
            for p in build["folder"].rglob("*"):
                if p.is_file():raw.write(p,"ci/"+p.relative_to(build["folder"]).as_posix())
            for label,sr in revisions.items():raw.write(sr.database,"replicas/"+label+".sqlite")
    save(out/"events.json",dict(at=now(),stages=stages,dbt_verified=verified,deliveries=delivery,build=build["id"],
                                dataset=pin((BASE/"source.json").read_bytes()),candidate=pin(CANDIDATE.read_bytes())))


def run(out,validator):
    out.mkdir(parents=True,exist_ok=False)
    save(out/"protocol.json",dict(registered_at=now(),candidate=pin(CANDIDATE.read_bytes()),seed=pin((BASE/"source.json").read_bytes()),
         rounds=30,events_per_batch=11,financial_cost="Local reference hardware; no provider charges",
         reference_gold="A October=800 + round + 3 if odd; November=350; rollback returns 800 and 350. Derived from frozen A.tsv.",
         timezone="UTC receipt clock; civil business dates in source; independent socket/network propagation not claimed.",
         profile="6 isolated destinations, each with five successive distinct updates; five can roll back to pre-batch checkpoint; firm cap 11 deliveries per destination."))
    with TemporaryDirectory(prefix="eaief-report30-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()/"package";home.mkdir()
        with ZipFile(CANDIDATE) as bundle:
            pins=json.loads(bundle.read("inventory.json"))
            for k,v in pins.items():
                p=(home/k).resolve();b=bundle.read(k)
                assert p.is_relative_to(home) and pin(b)==v
                p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
        def one(first):
            dest=out/f"group-{first:02}";dest.mkdir();work=home.parent/f"work-{first:02}";work.mkdir()
            command=[sys.executable,"-I","-B","-X","utf8",__file__,"--batch",str(home),str(work),str(dest),str(first),str(validator)]
            p=subprocess.run(command,capture_output=True)
            if p.returncode:
                (dest/"diagnostic.txt").write_bytes(p.stderr)
                for log in work.rglob("*.log"):
                    if log.name in {"build.py.log","verify.py.log","dbt.log"}:
                        (dest/(str(pin(str(log).encode())[:8])+"-"+log.name)).write_bytes(log.read_bytes())
                raise RuntimeError("Native batch failed; see "+str(dest))
        with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(one,range(1,31,5)))
    groups=[json.loads(x.read_bytes()) for x in sorted(out.glob("group-*/events.json"))]
    stages=[row for g in groups for row in g["stages"] if row["round"]]
    changes=[row for g in groups for row in g["deliveries"]]
    assert len({r["watermark"] for r in stages})==len(stages)==30
    assert len(changes)==66 and sum(r["verb"]=="rollback" for r in changes)==30
    def p95(values):
        return sorted(values)[(95*len(values)+99)//100-1]
    def ms(a,b):
        return 1000*(datetime.fromisoformat(b)-datetime.fromisoformat(a)).total_seconds()
    save(out/"summary.json",dict(candidate=pin(CANDIDATE.read_bytes()),rounds=len(stages),reported_unknown_old_views=len(stages),
          received_deliveries=len(changes),round_rollbacks=30,distinct_source_marks=30,actual_deletions=sum(r["deleted_late_rows"] for r in stages),
          late_insertions=sum(r["inserted_late_rows"] for r in stages),p95_commit_to_queryable_ms=p95([ms(r["commit"],r["queryable"]) for r in stages]),
          p95_publish_to_receipt_ms=p95([ms(r["published"],r["received"]) for r in changes]),groups=[dict(path=p.relative_to(out).as_posix(),
          sha256=pin(p.read_bytes())) for p in sorted(out.glob("group-*/*")) if p.name in {"native.zip","events.json","recipient.sqlite"}],
          vendor_specific="Original named Fabric/SSRS service qualification requires those implementations."))


if __name__=="__main__":
    if sys.argv[1]=="--batch":
        batch(*(Path(x).resolve() for x in sys.argv[2:5]),int(sys.argv[5]),Path(sys.argv[6]).resolve())
    else:
        run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
