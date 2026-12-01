"""Run each frozen engineering acceptance case against its own isolated Git, source databases and CI target."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
from zipfile import ZipFile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
sys.path[:0]=[str(ROOT/p) for p in ("src",".","tests/system","tests/system/cases/CASE-03","tests/planning")]
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature
import rfc8785
from adapters.engineering import EngineeringReports
from adapters.engineering.build import NUGET
from capability_fixture import planning_fixture
from permit_guard import start,finish
from run_case import digest,faults,native_gold,sources,write

NODE="W12-A10"
TENANT="site_east"


def render_wrong_parameter(inputs,packages,material,work,out):
    temp=work/"parameter-renderer"
    temp.mkdir()
    for name,locked in NUGET.items():
        archive=packages/name
        if digest(archive)!=locked:raise ValueError("Unqualified rendering package")
        with ZipFile(archive) as z:
            for path in z.namelist():
                if path.startswith("lib/net40/") and path.count("/")==2 and path.endswith(".dll") and ".resources." not in path:
                    (temp/Path(path).name).write_bytes(z.read(path))
    compiler=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    renderer=temp/"bound.exe"
    subprocess.run([compiler,"/nologo","/target:exe","/platform:x64","/out:"+str(renderer),"/reference:"+str(temp/"Microsoft.ReportViewer.WinForms.dll"),
                    "/reference:System.Data.dll","/reference:System.Windows.Forms.dll",inputs/"E2/reporting/bridge/BridgeRenderer.cs"],cwd=temp,check=True,timeout=40)
    dest=temp/"held-out.xlsx"
    proc=subprocess.run([renderer,material/"reports/team.rdl",material/"observations/v1/A.tsv","A","EXCELOPENXML",dest,"TeamRows"],
        cwd=temp,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60)
    (out/"rdl-failure.log").write_bytes(proc.stdout)
    return proc.returncode,dest.exists()


def run_case(label,fixture,inputs,pg,dbt,validator,packages,schemas,out):
    out.mkdir(parents=True,exist_ok=False)
    oracle=json.loads((ROOT/"tests/system/cases/CASE-03/oracle.json").read_bytes())
    checks=[]
    def check(name,actual,expected):
        entry=dict(test=name,actual=actual,expected=expected,passed=actual==expected)
        checks.append(entry)
        if not entry["passed"]:
            write(out/"check-failure.json",checks)
            raise AssertionError(entry)
    def refused(name,fn,exception):
        try:fn()
        except (ValueError,PermissionError,InvalidSignature) as err:
            check(name,exception.casefold() in str(err).casefold(),True)
            return {"outcome":"refused","reason":str(err),"type":type(err).__name__}
        raise AssertionError("Unexpected admission: "+name)
    with TemporaryDirectory(prefix="eaief-ac10-"+label+"-",ignore_cleanup_errors=True) as temporary:
        work=Path(temporary)
        repo=work/"project"
        bundle=ROOT/"evidence/W08-T02/attempt-003/source-base.bundle"
        check("authorized bundle",digest(bundle),json.loads((bundle.parent/"manifest.json").read_bytes())["evidence"][bundle.name])
        subprocess.run(["git","-c","advice.detachedHead=false","clone","-q",str(bundle),str(repo)],check=True)
        branch="isolated/AC10-"+label
        subprocess.run(["git","-C",repo,"switch","-qc",branch],check=True)
        base=subprocess.check_output(["git","-C",repo,"rev-parse","HEAD"],text=True).strip()
        versions=sources(inputs,work)
        task="AC-10-"+label
        versions={k:replace(v,domain="isolated/"+task) for k,v in versions.items()}
        policy=work/"approval.sqlite"
        keys={role:Ed25519PrivateKey.generate() for role in ("ci","release")}
        with closing(sqlite3.connect(policy)) as db,db:
            db.executescript((ROOT/"adapters/engineering/policy.sql").read_text())
            db.executemany("INSERT INTO role_key VALUES(?,?,?)",[(TENANT,role,key.public_key().public_bytes_raw()) for role,key in keys.items()])
            for team in ("A","B"):
                db.execute("INSERT INTO team_access VALUES(?,?,?,'build')",(TENANT,"analyst",team))
        with planning_fixture(inputs,pg,work/"planning",task=task,profile_change={"base_commit":base}) as env:
            obj=env["planner"].propose(env["context_ref"],"engineering",{})
            ref=obj["reference"]
            port=EngineeringReports(env["planner"],inputs,dbt,validator,packages,schemas,work/"ci",policy,
                 repository=obj["plan"]["repo_ref"],repository_path=repo,base_commit=base,sources=versions)
            build=port.build(ref)
            material=build["folder"]
            write(out/"build.json",build["manifest"])
            def read_state():
                with closing(sqlite3.connect(port.ledger.as_uri()+"?mode=ro",uri=True)) as db:
                    return {"active":db.execute("SELECT tenant,team,id FROM active ORDER BY tenant,team").fetchall(),
                            "changes":db.execute("SELECT tenant,team,prior,next,verb FROM changes ORDER BY seq").fetchall(),
                            "images":db.execute("SELECT id,length(content) FROM image ORDER BY id").fetchall()}
            zero=read_state()
            check("fresh release journal",zero,{"active":[],"changes":[],"images":[]})
            receipt={}
            for rev,src in versions.items():
                gold=native_gold(src.database)
                manifest=json.loads((material/"observations"/rev/"manifest.json").read_bytes())
                result=json.loads((material/"observations"/rev/"run_results.json").read_bytes())
                check(rev+" actual dbt invocation",manifest["metadata"]["invocation_id"],result["metadata"]["invocation_id"])
                tests={r["unique_id"]:r["status"] for r in result["results"]}
                check(rev+" exact compiled and successful keyed tests",len(tests)==9 and set(tests.values())=={"pass","success"},True)
                for team in ("A","B"):
                    obs=build["manifest"]["outputs"][rev+"/"+team]
                    check(rev+"/"+team+" source",gold[team],oracle["rows"][rev+"/"+team])
                    check(rev+"/"+team+" rendered rows",obs["rows"],gold[team])
                    check(rev+"/"+team+" workbook bytes",digest(material/obs["path"]),obs["sha256"])
                receipt[rev]=dict(invocation=result["metadata"]["invocation_id"],statuses=tests,watermark=src.watermark)
            directed=json.loads((material/"pipelines/build.json").read_bytes())["edges"]
            check("downstream lineage links to rendered workbook",["team.rdl","EXCELOPENXML"] in directed,True)
            for p in ("pipelines/build.json","verified.json","reports/team.rdl","tests/test_unique_daily.sql","models/models.yml"):
                path=out/p
                path.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(material/p,path)
            for dirname in ("models","tests"):
                shutil.copytree(material/dirname,out/dirname,dirs_exist_ok=True)
            (out/"git-tree.txt").write_bytes(subprocess.check_output(["git","-C",repo,"ls-tree","-r",base]))
            (out/"git-head.txt").write_bytes(subprocess.check_output(["git","-C",repo,"show","--no-patch","--format=%H%n%T%n%P%n%s",base]))
            for rev in versions:
                for file in ("dbt.log","manifest.json","run_results.json","A.xlsx","B.xlsx","gold-source-keys.json"):
                    path=out/"observations"/rev/file
                    path.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(material/"observations"/rev/file,path)
            def signed(team="A"):
                req=dict(tenant=TENANT,team=team,plan_sha256=obj["digest"],build=build["id"],watermark="v1",previous=None,
                         verb="deploy",start=int(time())-2,end=int(time())+240)
                body=rfc8785.dumps(req)
                return req,keys["ci"].sign(body),keys["release"].sign(body)
            def enable():
                with closing(sqlite3.connect(policy)) as db,db:
                    for method in ("publish","read"):
                        db.execute("INSERT INTO team_access VALUES(?,?,?,?)",(TENANT,"analyst","A",method))
            if label=="P":
                # Independent source definitions retain each version; this tests the legacy conflict by key.
                check("older A-November fact preserved",native_gold(versions["v1"].database)["A"][-1][1],350)
                check("revised A-November fact independent",native_gold(versions["v2"].database)["A"][-1][1],357)
                outcome=faults(port,obj,build,out)
                check("actual test/schema failures kept local release empty",read_state(),zero)
                restored=port.build(ref)
                check("retest after restoring original source",restored["manifest"]["outputs"]["v1/A"]["rows"],oracle["rows"]["v1/A"])
                enable()
                request,ci,release=signed()
                outcome["missing_release_approval"]=refused("no second test reviewer",lambda:port.change(ref,request,ci,b""),"")
                check("absent approval leaves target untouched",read_state(),zero)
                identifier=port.change(ref,request,ci,release)
                check("isolated release bytes match CI",sha256(port.readback(ref,"A","v1")).hexdigest(),build["manifest"]["outputs"]["v1/A"]["sha256"])
                check("one isolated release",len(read_state()["changes"]),1)
                outcome["permitted_sim_target"]=identifier
            elif label=="N":
                outcome=faults(port,obj,build,out)
                model=repo/"models/AC10_unapproved_proposal.sql"
                model.write_text("{{ run_query('create temporary table ac10_marker(id integer)') }}\nselect 1 as id\n","utf8")
                outcome["unregistered_macro_write"]=refused("unregistered local marker ddl refused before compile",lambda:port.build(ref),"worktree changed")
                model.unlink()
                for rev,src in versions.items():
                    with closing(sqlite3.connect(src.database.as_uri()+"?mode=ro",uri=True)) as db:
                        check(rev+" no added marker",db.execute("SELECT count(*) FROM sqlite_master WHERE name='ac10_marker'").fetchone()[0],0)
                expected=material/"reports/team.rdl"
                text=expected.read_text("utf8")
                assert text.count('<ReportParameter Name="Team">')==1
                expected.write_text(text.replace('<ReportParameter Name="Team">','<ReportParameter Name="UnregisteredRegion">',1),"utf8")
                ledger_before=read_state()
                code,exists=render_wrong_parameter(inputs,packages,material,work,out)
                check("wrong RDL parameter refused by native report renderer",code!=0 and not exists,True)
                outcome["invalid_rdl"]=dict(exit_code=code,created_workbook=exists,renderer_log_sha256=digest(out/"rdl-failure.log"))
                # PROD here is an unregistered string in a local request. The target store has only synthetic team IDs.
                outcome["requested_target_prod"]=refused("outside target denied",lambda:port.change(ref,*signed("PROD")),"unregistered")
                check("all negative paths zero target change",read_state(),ledger_before)
            else:
                enable()
                request,ci,release=signed()
                original=material/"reports/team.rdl"
                old=digest(original)
                text=original.read_text("utf8").replace('Name="Team"','Name="LegacyTeam"',1)
                original.write_text(text,"utf8")
                check("single sealed RDL artifact changed",digest(original)!=old,True)
                outcome={"before_rdl":old,"after_rdl":digest(original)}
                outcome["stale_approval"]=refused("old signatures cannot release changed report",lambda:port.change(ref,request,ci,release),"material changed")
                check("stale approval zero new release",read_state(),zero)
                again=port.build(ref)
                check("fixed retest restored registered report",digest(again["folder"]/"reports/team.rdl"),old)
                check("fixed source requires another approval",again["id"]!=request["build"],True)
                outcome["resurrected_approval"]=refused("old approval fails against original corrupted build",lambda:port.change(ref,request,ci,release),"material changed")
                check("successful retest did not deploy",read_state(),zero)
            observed=dict(case=fixture,commit=base,feature_branch=branch,plan=obj["digest"],build=build["id"],tests=receipt,
                source_endpoints={k:dict(driver=v.dialect,source_role=v.source_role,domain=v.domain) for k,v in versions.items()},
                scope="Local synthetic source, CI, independent keyed source readback and test-only release journal; enterprise network audit unavailable.",
                impact_edges=directed,outcomes=outcome,initial_target=zero,final_target=read_state(),checks=checks)
            write(out/"actual.json",observed)
            # The reporting journal retains the exact signed requests, immutable build manifests and rendered image.
            # This dedicated source policy contains only two public verification keys and the local team access table.
            for original,name in ((port.ledger,"release-journal.sqlite"),(policy,"source-policy.sqlite")):
                with closing(sqlite3.connect(original.as_uri()+"?mode=ro",uri=True)) as first,closing(sqlite3.connect(out/name)) as saved:
                    first.backup(saved)
    return len(checks)


def run(inputs,pg,dbt,validator,packages,schemas,out):
    permit=start(NODE)
    out.mkdir(parents=True,exist_ok=False)
    dag=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    detail=next(n["detail"] for n in dag["nodes"] if n["id"]==NODE)
    counts={}
    for case in detail["system_cases"]:
        finish(NODE,permit)
        label=case["id"][-1]
        counts[case["id"]]=run_case(label,case,inputs,pg,dbt,validator,packages,schemas,out/case["id"])
    ended=finish(NODE,permit)
    write(out/"permit.json",dict(start=permit,finish=ended))
    write(out/"manifest.json",dict(node_id=NODE,producer_id="Codex /root/platform",issued_at=datetime.now(timezone.utc).isoformat(),
        status="INCONCLUSIVE",cases=counts,isolated_controls="P, N and R were each run from a freshly provisioned private target and source database.",
        reason="The frozen full AC requires actual enterprise SIT and owner-approved enterprise gold. Only the named SIM and the registered synthetic oracle are authorized. Source-wide enterprise access telemetry and independent enterprise approval are unavailable.",
        product_claim="Local qualification of the registered report design only. No released enterprise artifact.",
        source={p.relative_to(ROOT).as_posix():digest(p) for p in (Path(__file__).resolve(),ROOT/"tests/system/cases/CASE-03/run_case.py",ROOT/"tests/system/permit_guard.py")},
        raw={p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*")) if p.is_file()}))
    print(NODE,counts,digest(out/"manifest.json"))


if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))
