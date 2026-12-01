"""Exercise a new registered team, source revision and accounting period using actual build and release paths."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
from zipfile import ZipFile, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"tests/system/acceptance/owner-local"))
import reconcile as baseline
import workspace
from capability_fixture import planning_fixture
from adapters.analytics import LocalSource
from adapters.engineering import EngineeringReports
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785


def run(out,validator):
    out.mkdir(parents=True,exist_ok=False)
    seal=ROOT/"evidence/reference-revision/20261130/f3-independent-seal-001/gold.json"
    gold=json.loads(seal.read_bytes())
    fixture=json.loads((ROOT/"tests/reference_revision/pilot-fixture.json").read_bytes())
    months=fixture["calendar"]["months"]
    cutoff=fixture["calendar"]["cutoff"]
    teams=["North","South"]
    task=baseline.TASK
    with TemporaryDirectory(prefix="eaief-generic-reports-",ignore_cleanup_errors=True) as tmp:
        work=Path(tmp); baselines={}
        for rev,expected in (("v1",baseline.GOLD),("v2",baseline.CORRECTED)):
            sr=baseline.create_source(work,rev)
            policy=work/(rev+".json")
            baseline.save(policy,dict(profile=workspace.period_binding(sr.database,baseline.MONTHS,20),watermark=sr.watermark))
            observed=baseline.productivity(sr.database,policy,0)
            measures={}
            for day,manager,units,hours in expected:
                cell=measures.setdefault((day[:7],manager),[0,0])
                cell[0]+=units;cell[1]+=hours
            want=[[*k,u,h,u/h] for k,(u,h) in sorted(measures.items())]
            assert observed["query"]["rows"]==want and observed["query"]["watermark"]==sr.watermark
            baselines[rev]=dict(watermark=sr.watermark,definition=json.loads(policy.read_bytes()),actual=observed,expected=want)
        baseline.save(out/"two-watermarks.json",baselines)
        src=work/"new-source.sqlite"
        with closing(sqlite3.connect(src)) as db,db:
            for table,shape in baseline.DATA.items():
                db.execute("CREATE TABLE "+table+"("+shape+")")
                db.executemany("INSERT INTO "+table+" VALUES("+",".join("?" for _ in shape.split(","))+")",fixture[table])
        source=LocalSource(baseline.TENANT,"analyst","sim-a-reader","isolated/"+task,"sqlite",src,baseline.analysis.snapshot(src))
        rev="leap-snapshot-2028"
        checkout=work/"checkout"
        subprocess.run(["git","-c","advice.detachedHead=false","clone","-q",ROOT/"evidence/W08-T02/attempt-003/source-base.bundle",checkout],check=True)
        commit=subprocess.check_output(["git","-C",checkout,"rev-parse","HEAD"],text=True).strip()
        authority=work/"authority.sqlite"
        keys={role:Ed25519PrivateKey.generate() for role in ("ci","release")}
        with closing(sqlite3.connect(authority)) as db,db:
            db.executescript((ROOT/"adapters/engineering/policy.sql").read_text())
            for role,key in keys.items():db.execute("INSERT INTO role_key VALUES(?,?,?)",(baseline.TENANT,role,key.public_key().public_bytes_raw()))
            db.executemany("INSERT INTO team_access VALUES(?,?,?,?)",[(baseline.TENANT,"analyst",t,m) for t in teams for m in ("build","publish","read")])
        with planning_fixture(baseline.analysis.INPUTS,baseline.analysis.PG,work/"planning",task=task,profile_change={"base_commit":commit}) as env:
            planner=env["planner"];packet=planner.propose(env["context_ref"],"engineering",{});ref=packet["reference"]
            api=EngineeringReports(planner,baseline.analysis.INPUTS,baseline.NATIVE,validator,baseline.TEMP/"eaief_e2_reportviewer_packages",
                 baseline.TEMP/"eaief-e3-rdl-schema-1125",work/"ci",authority,repository=packet["plan"]["repo_ref"],repository_path=checkout,
                 base_commit=commit,sources={rev:source},teams=teams,months=months,cutoff=cutoff)
            try:
                built=api.build(ref)
            except Exception:
                for log in (work/"ci").rglob("*.log"):
                    (out/(log.parent.name+"-"+log.name)).write_bytes(log.read_bytes())
                raise
            results=[]
            for team in teams:
                output=built["manifest"]["outputs"][rev+"/"+team]
                expected=[[r[0],r[2]] for r in gold["groups"] if r[1]==team]
                assert output["rows"]==expected
                now=int(time())
                req=dict(plan_sha256=packet["digest"],tenant=baseline.TENANT,team=team,build=built["id"],watermark=rev,previous=None,verb="deploy",start=now-1,end=now+300)
                args=[req,*(k.sign(rfc8785.dumps(req)) for k in keys.values())]
                first=api.change(ref,*args);again=api.change(ref,*args)
                physical=api.readback(ref,team,rev)
                assert first==again and sha256(physical).hexdigest()==output["sha256"]
                results.append(dict(team=team,version=rev,rows=output["rows"],expected=expected,receipt=first,workbook_sha256=output["sha256"]))
            with closing(sqlite3.connect(api.ledger.as_uri()+"?mode=ro",uri=True)) as db:
                native=db.execute("SELECT team,next,verb FROM changes ORDER BY seq").fetchall()
            assert native==[(r["team"],r["receipt"],"deploy") for r in results]
            baseline.save(out/"receipts.json",dict(build=built["id"],period=months,cutoff=cutoff,source=source.watermark,
                          independent_gold=sha256(seal.read_bytes()).hexdigest(),results=results,actual_journal=native))
            with ZipFile(out/"ci.zip","x",ZIP_DEFLATED) as z:
                for p in built["folder"].rglob("*"):
                    if p.is_file():z.write(p,p.relative_to(built["folder"]).as_posix())
                z.write(api.ledger,"release-journal.sqlite")


if __name__=="__main__":run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
