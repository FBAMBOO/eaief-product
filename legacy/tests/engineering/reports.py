"""Exercise the engineering plan, real two-version builds, both approvals, readback and rollback."""
from contextlib import closing
from hashlib import sha256
import json
from runpy import run_path
from pathlib import Path
import sqlite3
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
from zipfile import ZipFile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/analytics"),str(ROOT/"tests/planning")]
from adapters.analytics import LocalSource
from adapters.engineering import EngineeringReports
from capability_fixture import planning_fixture
seal=run_path(str(ROOT/"tests/analytics/product.py"))["seal"]

DATA={"work_fact":"work_id TEXT,employee_id TEXT,work_date TEXT,work_mode TEXT,units INTEGER",
      "time_fact":"time_id TEXT,employee_id TEXT,work_date TEXT,work_mode TEXT,hours REAL",
      "employee_dim":"employee_id TEXT,team TEXT,valid_from TEXT,valid_until TEXT"}


def run(inputs,pg,native,verify_python,nuget,schemas,out,*,observe_release=None):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(case,actual,expected):
        checks.append(dict(case=case,actual=actual,expected=expected,passed=actual==expected))
    def deny(name,fn):
        try:fn()
        except (PermissionError,ValueError,InvalidSignature):check(name,True,True)
        else:check(name,False,True)
    sources={}
    tenant,actor,task="site_east","analyst","engineering-plan"
    for rev in ("v1","v2"):
        rows=json.loads((inputs/"E3/integration/evidence-report-q11"/rev/"source.json").read_bytes())
        p=out/(rev+".sqlite")
        with closing(sqlite3.connect(p)) as db,db:
            for table,cols in DATA.items():
                db.execute("CREATE TABLE "+table+"("+cols+")")
                db.executemany("INSERT INTO "+table+" VALUES("+",".join("?" for _ in cols.split(","))+")",rows[table])
        digest=sha256(json.dumps(rows,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        sources[rev]=LocalSource(tenant,actor,"sim-a-reader","isolated/"+task,"sqlite",p,digest)
    auth=out/"authority.sqlite"
    keys={k:Ed25519PrivateKey.generate() for k in ("ci","release")}
    with closing(sqlite3.connect(auth)) as db,db:
        db.executescript((ROOT/"adapters/engineering/policy.sql").read_text("utf8"))
        db.executemany("INSERT INTO role_key VALUES(?,?,?)",[(tenant,k,v.public_key().public_bytes_raw()) for k,v in keys.items()])
        db.executemany("INSERT INTO team_access VALUES(?,?,?,?)",[(tenant,actor,t,m) for t in ("A","B") for m in ("read","build","publish")])
    temp_repository=TemporaryDirectory(prefix="eaief-report-git-")
    repository=Path(temp_repository.name)
    for name in ("models","tests","reports"):(repository/name).mkdir()
    for path in (inputs/"F11/input_v1/pilot/dbt_design").iterdir():
        shutil.copyfile(path,repository/("tests" if path.name.startswith("test_") else "models")/path.name)
    shutil.copyfile(inputs/"E2/reporting/bridge/spec.json",repository/"reports/spec.json")
    def git(*args):
        return subprocess.check_output(["git","-c","core.autocrlf=false","-C",repository,*args],stderr=subprocess.DEVNULL)
    git("init","-q")
    git("add","--","models","tests","reports")
    git("-c","user.name=EAIEF isolated fixture","-c","user.email=fixture@localhost","commit","-qm","Registered synthetic report inputs")
    base=git("rev-parse","HEAD").decode().strip()
    git("bundle","create",str(out/"source-base.bundle"),"HEAD")
    with planning_fixture(inputs,pg,out/"plan",task=task,profile_change={"base_commit":base}) as env:
        planner=env["planner"]
        packet=planner.propose(env["context_ref"],"engineering",{})
        ref=packet["reference"]
        def service(versions=sources):
            return EngineeringReports(planner,inputs,native,verify_python,nuget,schemas,out/"reports",auth,
                repository=packet["plan"]["repo_ref"],repository_path=repository,base_commit=base,sources=versions)
        port=service()
        build=port.build(ref)
        outputs=build["manifest"]["outputs"]
        check("actual artifacts",sorted(outputs),["v1/A","v1/B","v2/A","v2/B"])
        for k,v in outputs.items():
            check(k+" physical watermark",v["source_watermark"],sources[k[:2]].watermark)
            check(k+" parameter",v["parameter"],k[-1])
            check(k+" usable ZIP workbook",ZipFile(build["folder"]/v["path"]).testzip(),None)
        def ledger():
            with closing(sqlite3.connect(port.ledger)) as db:return db.execute("SELECT seq,team,prior,next,verb FROM changes ORDER BY seq").fetchall()
        def signed(version,team,previous=None,verb="deploy",**edit):
            request=dict(tenant=tenant,team=team,plan_sha256=packet["digest"],build=build["id"],watermark=version,
                         previous=previous,verb=verb,start=int(time())-60,end=int(time())+900)
            request.update(edit)
            body=rfc8785.dumps(request)
            return request,keys["ci"].sign(body),keys["release"].sign(body)
        deny("unpublished read",lambda:port.readback(ref,"A","v1"))
        a=signed("v1","A")
        deny("release signature is mandatory",lambda:port.change(ref,a[0],a[1],b""))
        deny("interchanged signing roles",lambda:port.change(ref,a[0],a[2],a[1]))
        deny("unqualified team",lambda:port.change(ref,*signed("v1","X")))
        deny("wrong watermark argument",lambda:port.change(ref,*signed("v3","A")))
        deny("expired approval",lambda:port.change(ref,*signed("v1","A",end=int(time())-1)))
        check("failed changes produce zero effects",ledger(),[])
        first=port.change(ref,*a)
        check("idempotent activation",port.change(ref,*a),first)
        port.change(ref,*signed("v1","B"))
        initial=port.readback(ref,"A","v1")
        if observe_release:observe_release(port,ref,"v1","initial")
        check("v1 initial readback",sha256(initial).hexdigest(),outputs["v1/A"]["sha256"])
        b=signed("v2","A",first)
        next_id=port.change(ref,*b)
        if observe_release:observe_release(port,ref,"v2","update")
        check("independent release restart reads v2",sha256(service().readback(ref,"A","v2")).hexdigest(),outputs["v2/A"]["sha256"])
        deny("readback version mismatch",lambda:port.readback(ref,"A","v1"))
        check("other team's release retained",sha256(port.readback(ref,"B","v1")).hexdigest(),outputs["v1/B"]["sha256"])
        check("changed seven source units",outputs["v2/A"]["rows"][-1][1]-outputs["v1/A"]["rows"][-1][1],7)
        deny("wrong pointer",lambda:port.change(ref,*signed("v1","A",first,"rollback")))
        check("approved rollback restores same image",port.change(ref,*signed("v1","A",next_id,"rollback")),first)
        if observe_release:observe_release(port,ref,"v1","rollback")
        check("independent rollback bytes",service().readback(ref,"A","v1")==initial,True)
        deny("superseded approval cannot re-deploy",lambda:port.change(ref,*b))
        before=ledger()
        with closing(sqlite3.connect(auth)) as db,db:
            db.execute("DELETE FROM team_access WHERE team='B' AND method='read'")
        deny("revoked reader",lambda:port.readback(ref,"B","v1"))
        with closing(sqlite3.connect(sources["v2"].database)) as db,db:
            db.execute("UPDATE work_fact SET units=units+2 WHERE work_id=(SELECT min(work_id) FROM work_fact)")
        deny("physical source drift stops build",lambda:service().build(ref))
        deny("wrong repo candidate",lambda:port.build(planner.propose(env["context_ref"],"query",env["params"]["query"])["reference"]))
        ctl=repository/"reports/spec.json"
        old=ctl.read_bytes()
        ctl.write_bytes(old+b" ")
        try:deny("dirty report checkout",lambda:port.build(ref))
        finally:ctl.write_bytes(old)
        artifact=build["folder"]/outputs["v2/A"]["path"]
        original=artifact.read_bytes()
        try:
            artifact.write_bytes(original+b"qa-tamper")
            deny("changed workbook stops activation",lambda:port.change(ref,*signed("v2","A",first)))
        finally:artifact.write_bytes(original)
        check("all refused operations preserve the release ledger",ledger(),before)
        check("one effect per approved transition",len(before),4)
        (out/"activation-readback.json").write_text(json.dumps(before,indent=2),encoding="utf8")
    temp_repository.cleanup()
    components=["adapters/engineering/"+f for f in ("__init__.py","inputs.json","build.py","verify.py","policy.sql")]
    seal("W08-T02",out,inputs,components+["tests/engineering/reports.py","tests/analytics/product.py","src/eaief/planning/__init__.py"],
        checks,"Locally registered engineering target, source readback at v1/v2, real dbt builds/tests, RDL schema, Team ReportViewer XLSX, trusted approvals, CAS, rollback.",
        "service/python -I -B tests/engineering/reports.py <verified> <pg> <dbt-python> <validator-python> <NuGets> <schemas> <fresh>")


if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
