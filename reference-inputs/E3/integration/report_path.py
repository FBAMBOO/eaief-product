"""Build two frozen synthetic source versions, render their actual dbt results, then publish/read back."""
import argparse
from contextlib import closing
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")

def sha(data):
    return hashlib.sha256(data).hexdigest()

def main(a):
    f1, e1, e2, out = [p.resolve() for p in (a.f1, a.e1, a.e2, a.out)]
    out.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(e1/"labs/integration"))
    from p08 import TABLES, data, oracle
    from common import Recorder
    from release import attest, bytes_for
    sys.path.insert(0, str(e2/"reporting/bridge"))
    from test_bridge import cells, DEPS
    from generate import compile_spec
    import duckdb
    from importlib.metadata import version
    rec = Recorder(out)
    inputs = data(f1)
    model = "fct_employee_productivity_daily"
    design = f1/"input_v1/pilot/dbt_design"
    spec = json.loads((e2/"reporting/bridge/spec.json").read_bytes())
    rdl = out/"team.rdl"
    rdl.write_bytes(compile_spec(spec))
    with tempfile.TemporaryDirectory(prefix="ei3report-") as td:
        tmp = Path(td)
        project = tmp/"project"
        models, tests, profile = project/"models", project/"tests", tmp/"profile"
        for folder in (models, tests, profile): folder.mkdir(parents=True)
        shutil.copyfile(design/"models.yml", models/"models.yml")
        (models/(model+".sql")).write_text((design/(model+".sql")).read_text(encoding="utf8").replace("))) hours", "))) AS hours"), encoding="utf8")
        for src in design.glob("test*.sql"):
            (tests/src.name).write_text(src.read_text(encoding="utf8").replace("sum(hours) hours", "sum(hours) AS hours"), encoding="utf8")
        (project/"dbt_project.yml").write_text("name: ei_sim\nversion: '1.0'\nconfig-version: 2\nprofile: sim\n", encoding="utf8")
        project_hashes = {p.relative_to(project).as_posix():sha(p.read_bytes()) for p in project.rglob("*") if p.is_file()}
        database = tmp/"data.duckdb"
        (profile/"profiles.yml").write_text(
            "sim:\n  target: local\n  outputs:\n    local:\n      type: duckdb\n      threads: 1\n"
            f"      path: '{database.as_posix()}'\n      schema: main\n      settings:\n        enable_external_access: false\n", encoding="utf8")
        with closing(duckdb.connect(str(database))) as db:
            db.execute("create schema approved")
            for table, cols in TABLES.items():
                cols = cols.replace("work_date varchar","work_date date").replace("valid_from varchar","valid_from date").replace("valid_until varchar","valid_until date")
                db.execute(f"create table approved.{table}({cols})")
                db.executemany(f"insert into approved.{table} values ({','.join('?' for _ in inputs[table][0])})", inputs[table])
        for name, (_, _, want) in DEPS.items():
            pkg = a.cache/name
            if sha(pkg.read_bytes()) != want: raise ValueError("NuGet digest "+name)
            with zipfile.ZipFile(pkg) as archive:
                for path in archive.namelist():
                    if path.startswith("lib/net40/") and path.count("/")==2 and path.endswith(".dll") and ".resources." not in path:
                        (tmp/Path(path).name).write_bytes(archive.read(path))
        csc = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        renderer = tmp/"renderer.exe"
        cmd = [csc, "/nologo", "/target:exe", "/platform:x64", "/out:"+str(renderer),
               "/reference:"+str(tmp/"Microsoft.ReportViewer.WinForms.dll"), "/reference:System.Data.dll",
               "/reference:System.Windows.Forms.dll", e2/"reporting/bridge/BridgeRenderer.cs"]
        proc = subprocess.run(cmd, capture_output=True)
        (out/"compile-renderer.log").write_bytes(proc.stdout+proc.stderr)
        proc.check_returncode()
        clean_env={k:os.environ[k] for k in ("SystemRoot","WINDIR","COMSPEC","TEMP","TMP","PATH","LANG","LC_ALL") if k in os.environ}
        clean_env.update(HOME=str(tmp), USERPROFILE=str(tmp), DBT_SEND_ANONYMOUS_USAGE_STATS="false", DO_NOT_TRACK="1", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        scopes={"reader-a":"A","reader-b":"B"}
        ci, publisher = secrets.token_bytes(32), secrets.token_bytes(32)
        ledger_file = tmp/"releases.sqlite"
        with closing(sqlite3.connect(ledger_file)) as ledger:
            ledger.executescript("""
                create table image(id text primary key,metadata text not null,content blob not null);
                create table live(team text primary key,id text);
                create table activation(seq integer primary key, team text, prior text, next text, verb text);
            """)
            def build(rev):
                folder=out/rev
                folder.mkdir()
                dbt_exe=Path(sys.executable).parent/"dbt.exe"
                if not dbt_exe.is_file(): dbt_exe=Path(sys.executable).parent/"Scripts/dbt.exe"
                command=[str(dbt_exe),"build","--project-dir",str(project),"--profiles-dir",str(profile),
                         "--target-path",str(tmp/rev),"--log-path",str(tmp/("log-"+rev)),"--no-partial-parse","--no-use-colors"]
                proc=subprocess.run(command,capture_output=True,env=clean_env,timeout=150,cwd=tmp)
                (folder/"dbt.log").write_bytes(proc.stdout+proc.stderr)
                proc.check_returncode()
                for name in ("manifest.json","run_results.json"): shutil.copyfile(tmp/rev/name,folder/name)
                manifest=json.loads((folder/"manifest.json").read_bytes())
                results=json.loads((folder/"run_results.json").read_bytes())
                expected={k:("success" if v["resource_type"]=="model" else "pass") for k,v in manifest["nodes"].items() if v["package_name"]=="ei_sim" and v["resource_type"] in ("model","test")}
                rec.check(rev+"-manifest", True, len(expected)==9 and len(results["results"])==9 and expected=={r["unique_id"]:r["status"] for r in results["results"]} and manifest["metadata"]["invocation_id"]==results["metadata"]["invocation_id"])
                src_digest=sha(bytes_for(inputs))
                write(folder/"source.json", inputs)
                def dataset(actor, team):
                    if scopes.get(actor)!=team: raise PermissionError("scope")
                    with closing(duckdb.connect(str(database),read_only=True)) as conn:
                        rows=conn.execute(f"""select team,strftime(work_date,'%Y-%m') as period, cast(sum(units) as bigint) from main.{model}
                            where team=? and work_date>=date '2026-10-01' and work_date<date '2026-12-01' and day(work_date)<=20 group by 1,2 order by 2""",[team]).fetchall()
                    return rows
                denied=False
                try: dataset("reader-a","B")
                except PermissionError: denied=True
                rec.check(rev+"-adapter-scope",True,denied)
                docs={}
                for actor,team in scopes.items():
                    rows=dataset(actor,team)
                    source=folder/(team+".tsv")
                    source.write_text("Team\tItem\tUnits\n"+"".join(f"{t}\t{m}\t{u}\n" for t,m,u in rows), encoding="utf8")
                    file=folder/(team+".xlsx")
                    proc=subprocess.run([renderer,rdl,source,team,"EXCELOPENXML",file,"TeamRows"],cwd=tmp,capture_output=True,timeout=55)
                    (folder/(team+"-renderer.log")).write_bytes(proc.stdout+proc.stderr)
                    proc.check_returncode()
                    source_rows=[[m,int(u)] for m,t,u,_,_ in oracle(inputs,20) if t==team]
                    expected=[[f"Team {team} | Count {len(source_rows)} | Total {sum(u for _,u in source_rows)}"],*source_rows]
                    rec.check(rev+"-"+team+"-source-to-xlsx",expected,cells(file))
                    metadata=dict(target="SIM-local",actor_scope=team,watermark=rev,source_snapshot=src_digest,project=project_hashes,
                                  invocation=manifest["metadata"]["invocation_id"],manifest=sha((folder/"manifest.json").read_bytes()),
                                  results=sha((folder/"run_results.json").read_bytes()),rdl=sha(rdl.read_bytes()),dataset=sha(source.read_bytes()),
                                  renderer=sha((e2/"reporting/bridge/BridgeRenderer.cs").read_bytes()),artifact=sha(file.read_bytes()))
                    docs[team]=metadata
                    write(folder/(team+"-binding.json"),metadata)
                return docs
            def activate(doc,body,prior,verb,ci_sig,release_sig):
                identifier=sha(bytes_for(doc))
                team=doc["actor_scope"]
                request={"target":doc["target"],"team":team,"from":prior,"to":identifier,"verb":verb}
                if not (hmac.compare_digest(attest("ci",ci,doc),ci_sig) and hmac.compare_digest(attest("publisher",publisher,request),release_sig)): return "unapproved"
                if sha(body)!=doc["artifact"]: return "artifact_mismatch"
                with ledger:
                    ledger.execute("begin immediate")
                    old=ledger.execute("select id from live where team=?",(team,)).fetchone()
                    if (old[0] if old else None)!=prior: return "stale"
                    known=ledger.execute("select 1 from activation where team=? and next=?",(team,identifier)).fetchone()
                    if verb=="rollback" and not known: return "unseen"
                    ledger.execute("insert or ignore into image values(?,?,?)",(identifier,json.dumps(doc),body))
                    ledger.execute("insert or replace into live values(?,?)",(team,identifier))
                    ledger.execute("insert into activation(team,prior,next,verb) values(?,?,?,?)",(team,prior,identifier,verb))
                return "active"
            def change(doc,prior=None,verb="deploy",file=None):
                team=doc["actor_scope"]
                identifier=sha(bytes_for(doc))
                body=(file or out/doc["watermark"]/(team+".xlsx")).read_bytes()
                request={"target":doc["target"],"team":team,"from":prior,"to":identifier,"verb":verb}
                return activate(doc,body,prior,verb,attest("ci",ci,doc),attest("publisher",publisher,request))
            def observe(actor,requested_team,rev):
                if scopes.get(actor)!=requested_team: return "scope_denied"
                with closing(sqlite3.connect(ledger_file.as_uri()+"?mode=ro",uri=True)) as ro:
                    row=ro.execute("select i.id,i.metadata,i.content from live l join image i on l.id=i.id where team=?",(requested_team,)).fetchone()
                if not row: return "no_release"
                ident,raw,content=row
                doc=json.loads(raw)
                if sha(bytes_for(doc))!=ident or doc["actor_scope"]!=requested_team or doc["artifact"]!=sha(content): return "invalid"
                if doc["watermark"]!=rev: return "wrong_watermark"
                return sha(content)
            first=build("v1")
            rec.check("other-team-bytes-under-A-binding","artifact_mismatch",change(first["A"],file=out/"v1/B.xlsx"))
            rec.check("reject-before-activation","no_release",observe("reader-a","A","v1"))
            for team in ("A","B"): rec.check("activate-v1-"+team,"active",change(first[team]))
            change_key="2026-11-01:e1:w1"
            with closing(duckdb.connect(str(database))) as db:
                db.execute("update approved.work_fact set units=units+7 where work_id=?",[change_key])
            inputs["work_fact"]=[(*r[:-1],r[-1]+7) if r[0]==change_key else r for r in inputs["work_fact"]]
            second=build("v2")
            old=sha(bytes_for(first["A"]))
            new=sha(bytes_for(second["A"]))
            rec.check("unapproved-publish","unapproved",activate(second["A"],(out/"v2/A.xlsx").read_bytes(),old,"deploy",attest("ci",ci,second["A"]),""))
            rec.check("activate-v2-A","active",change(second["A"],old))
            rec.check("v2-read-back",second["A"]["artifact"],observe("reader-a","A","v2"))
            rec.check("no-B-reader-for-A","scope_denied",observe("reader-b","A","v2"))
            rec.check("rollback-v1-A","active",change(first["A"],new,"rollback"))
            rec.check("no-stale-watermark","wrong_watermark",observe("reader-a","A","v2"))
            rec.check("pinned-historical-read",first["A"]["artifact"],observe("reader-a","A","v1"))
            del scopes["reader-a"]
            rec.check("revoked-reader-after-rollback","scope_denied",observe("reader-a","A","v1"))
            audit=ledger.execute("select seq,team,prior,next,verb from activation order by seq").fetchall()
            write(out/"activations.json",audit)
            rec.check("only-approved-activations",4,len(audit))
        write(out/"runtime.json",dict(python=sys.version,dbt=version("dbt-core"),dbt_duckdb=version("dbt-duckdb"),duckdb=duckdb.__version__,
                                      csc_sha256=sha(csc.read_bytes()),nuget={k:v[-1] for k,v in DEPS.items()}))
        rec.finish()

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("f1","e1","e2","out","cache"): p.add_argument("--"+name,type=Path,required=True)
    main(p.parse_args())
