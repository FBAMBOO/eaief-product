"""ABI-isolated dbt and ReportViewer build worker for registered local source versions."""
from contextlib import closing
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZipFile

MODEL="fct_employee_productivity_daily"
NUGET={"microsoft.reportingservices.reportviewercontrol.winforms.150.1652.0.nupkg":"364524d2d9959c9ee0a726aa27e70cc25a8cd083fdcd497fdce96ad14e5ebc0c",
       "microsoft.sqlserver.types.14.0.1016.290.nupkg":"c60aba9badc482ffd508b3335c93958dc74c00592a13d52195a099f5a9ba9456"}


def pin(path):return sha256(path.read_bytes()).hexdigest()


def main(out):
    import duckdb
    lock={k:version(k) for k in ("dbt-core","dbt-duckdb","duckdb")}
    if sys.version_info[:3]!=(3,14,10) or lock!={"dbt-core":"1.12.7","dbt-duckdb":"1.11.1","duckdb":"1.4.2"}:
        raise ValueError("dbt ABI or dependency lock changed")
    job=json.loads((out/"job.json").read_bytes())
    teams=job.get("team_files",{"A":"A","B":"B"})
    versions=job.get("version_files",{k:k for k in job["sources"]})
    months=job.get("months",["2026-10","2026-11"])
    cutoff=job.get("cutoff",20)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"analytics"))
    from periods import independently_group,month_pair
    month_pair(months,cutoff)
    verified=Path(job["verified"])
    for name,expected in json.loads(Path(__file__).with_name("inputs.json").read_bytes()).items():
        if pin(verified/name)!=expected:raise ValueError("Unqualified tool or template: "+name)
    sys.path[:0]=[str(verified/"E2/reporting/bridge"),str(verified/"E1/labs/integration")]
    from generate import compile_spec
    import p08
    design=verified/"F11/input_v1/pilot/dbt_design"
    for name in ("models","reports","tests","pipelines","observations"):
        (out/name).mkdir()
    for path in design.iterdir():
        folder="tests" if path.name.startswith("test_") else "models"
        sql=path.read_text("utf8").replace("))) hours","))) AS hours").replace("sum(hours) hours","sum(hours) AS hours")
        (out/folder/path.name).write_text(sql,encoding="utf8")
    rdl=out/"reports/team.rdl"
    rdl.write_bytes(compile_spec(json.loads((verified/"E2/reporting/bridge/spec.json").read_bytes())))
    pipeline=dict(plan_digest=job["plan"]["digest"],base_commit=job["plan"]["plan"]["base_commit"],parameters={"Team":list(teams),"months":months,"cutoff":cutoff},
        sources={k:v["watermark"] for k,v in job["sources"].items()},edges=[[n,MODEL] for n in p08.TABLES]+[[MODEL,"TeamRows"],["TeamRows","team.rdl"],["team.rdl","EXCELOPENXML"]],
        steps=["dbt build","keyed team dataset","RDL Team parameter render","independent workbook verification"],runtime=lock)
    (out/"pipelines/build.json").write_text(json.dumps(pipeline,indent=2),encoding="utf8")
    with TemporaryDirectory(prefix="eaief-report-build-") as short:
        tmp=Path(short)
        project=tmp/"project";project.mkdir()
        for kind in ("models","tests"):shutil.copytree(out/kind,project/kind)
        (project/"dbt_project.yml").write_text("name: ei_sim\nversion: '1.0'\nconfig-version: 2\nprofile: sim\n",encoding="utf8")
        renderer=tmp/"renderer.exe"
        render_rdl=tmp/"team.rdl"
        shutil.copyfile(rdl,render_rdl)
        for name,expected in NUGET.items():
            pkg=Path(job["packages"])/name
            if pin(pkg)!=expected:raise ValueError("Unqualified renderer package")
            with ZipFile(pkg) as src:
                for entry in src.namelist():
                    if entry.startswith("lib/net40/") and entry.count("/")==2 and entry.endswith(".dll") and ".resources." not in entry:
                        (tmp/Path(entry).name).write_bytes(src.read(entry))
        compiler=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if pin(compiler)!="46809206887326d2d24db1eff1f3064de972c3451abe766b49111450a5e08e00":raise ValueError("Unqualified C# compiler")
        subprocess.run([compiler,"/nologo","/target:exe","/platform:x64","/out:"+str(renderer),
            "/reference:"+str(tmp/"Microsoft.ReportViewer.WinForms.dll"),"/reference:System.Data.dll","/reference:System.Windows.Forms.dll",
            verified/"E2/reporting/bridge/BridgeRenderer.cs"],cwd=tmp,check=True,timeout=40)
        env={k:os.environ[k] for k in ("SystemRoot","WINDIR","COMSPEC","TEMP","TMP","PATH","LANG","LC_ALL") if k in os.environ}
        env.update(HOME=str(tmp),USERPROFILE=str(tmp),DBT_SEND_ANONYMOUS_USAGE_STATS="false",DO_NOT_TRACK="1",PYTHONUTF8="1")
        executable=Path(sys.executable).parent/"Scripts/dbt.exe"
        if not executable.exists():executable=Path(sys.executable).parent/"dbt.exe"
        for rev,source in job["sources"].items():
            started=monotonic()
            stem=versions[rev]
            folder=out/"observations"/stem
            folder.mkdir()
            dbfile=tmp/(stem+".duckdb")
            with closing(sqlite3.connect(Path(source["database"]).as_uri()+"?mode=ro",uri=True)) as src,closing(duckdb.connect(str(dbfile))) as target:
                src.execute("BEGIN")
                snapshot={}
                target.execute("CREATE SCHEMA approved")
                for table,definition in p08.TABLES.items():
                    shape=[r[1] for r in src.execute("PRAGMA table_info("+table+")")]
                    if shape!=[col.split()[0] for col in definition.split(",")]:raise ValueError("Schema drift")
                    rows=src.execute("SELECT * FROM "+table+" ORDER BY rowid").fetchall()
                    snapshot[table]=rows
                    definition=definition.replace("work_date varchar","work_date date").replace("valid_from varchar","valid_from date").replace("valid_until varchar","valid_until date")
                    target.execute("CREATE TABLE approved."+table+"("+definition+")")
                    if rows:target.executemany("INSERT INTO approved."+table+" VALUES("+",".join("?" for _ in shape)+")",rows)
                raw=json.dumps(snapshot,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
                if sha256(raw).hexdigest()!=source["watermark"]:raise ValueError("Wrong physical source watermark")
                independently_group(snapshot,months,cutoff)
                (folder/"source.json").write_bytes(raw)
            (tmp/"profiles.yml").write_text("sim:\n  target: local\n  outputs:\n    local:\n      type: duckdb\n      threads: 1\n"
                +"      path: '"+dbfile.as_posix()+"'\n      schema: main\n      settings:\n        enable_external_access: false\n",encoding="utf8")
            with (folder/"dbt.log").open("wb") as log:
                subprocess.run([executable,"build","--project-dir",project,"--profiles-dir",tmp,"--target-path",tmp/stem,"--log-path",tmp/("log-"+stem),
                                "--no-partial-parse","--no-use-colors"],stdout=log,stderr=subprocess.STDOUT,env=env,cwd=tmp,check=True,timeout=150)
            for name in ("manifest.json","run_results.json"):shutil.copyfile(tmp/stem/name,folder/name)
            with closing(duckdb.connect(str(dbfile),read_only=True)) as db:
                for team,file in teams.items():
                    rows=db.execute("SELECT team,strftime(work_date,'%Y-%m'),CAST(sum(units) AS BIGINT) FROM main."+MODEL+
                        " WHERE team=? AND strftime(work_date,'%Y-%m') IN (?,?) AND day(work_date)<=? GROUP BY 1,2 ORDER BY 2",[team,*months,cutoff]).fetchall()
                    table=folder/(file+".tsv")
                    table.write_text("Team\tItem\tUnits\n"+"".join(f"{t}\t{m}\t{u}\n" for t,m,u in rows),encoding="utf8")
                    render_input,render_output=tmp/"team.tsv",tmp/"team.xlsx"
                    shutil.copyfile(table,render_input)
                    with (folder/(file+"-render.log")).open("wb") as log:
                        subprocess.run([renderer,render_rdl,render_input,team,"EXCELOPENXML",render_output,"TeamRows"],stdout=log,stderr=subprocess.STDOUT,cwd=tmp,check=True,timeout=55)
                    shutil.copyfile(render_output,folder/(file+".xlsx"))
                    render_output.unlink()
            (folder/"cost.json").write_text(json.dumps(dict(wall_seconds=monotonic()-started,source_rows={k:len(v) for k,v in snapshot.items()},unit="local observed")),encoding="utf8")


if __name__=="__main__":main(Path(sys.argv[1]).resolve())
