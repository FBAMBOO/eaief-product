"""Independently compile, run and read back thirty synthetic source versions using the native build workers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import gettempdir,TemporaryDirectory
from zipfile import ZipFile,ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[3]
INPUT=ROOT/".runtime/verified"
TABLES={"work_fact":"work_id TEXT,employee_id TEXT,work_date TEXT,work_mode TEXT,units INTEGER",
        "time_fact":"time_id TEXT,employee_id TEXT,work_date TEXT,work_mode TEXT,hours REAL",
        "employee_dim":"employee_id TEXT,team TEXT,valid_from TEXT,valid_until TEXT"}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def batch(first,count,home,out,validator):
    group=f"{first:02d}-{first+count-1:02d}"
    work=home/group
    work.mkdir()
    temp=Path(gettempdir())
    sources={}
    for i in range(first,first+count):
        rev=f"r{i:02d}"
        seed=json.loads((INPUT/"E3/integration/evidence-report-q11/v1/source.json").read_bytes())
        target=next(row for row in seed["work_fact"] if row[1]=="e1" and row[2].startswith("2026-11") and row[3]=="production")
        target[-1]+=i
        path=home/(rev+".sqlite")
        with closing(sqlite3.connect(path)) as db,db:
            for t,schema in TABLES.items():
                db.execute("CREATE TABLE "+t+"("+schema+")")
                db.executemany("INSERT INTO "+t+" VALUES("+",".join("?" for _ in schema.split(","))+")",seed[t])
        pin=sha256(json.dumps(seed,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        sources[rev]=dict(database=str(path),watermark=pin)
    # This workbook-only job has no release operation. The separately logged product lifecycle owns activation.
    plan=dict(scope="local synthetic native build and report readback",source_watermarks={k:v["watermark"] for k,v in sources.items()})
    job=dict(verified=str(INPUT),packages=str(temp/"eaief_e2_reportviewer_packages"),schemas=str(temp/"eaief-e3-rdl-schema-1125"),
             sources=sources,plan=dict(digest=sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest(),
                                       plan=dict(base_commit=subprocess.check_output(["git","-C",ROOT,"rev-parse","HEAD"],text=True).strip())))
    (work/"job.json").write_text(json.dumps(job),"utf8")
    for exe,cmd in ((temp/"e3q11c/dbt/python.exe","build"),(validator,"verify")):
        subprocess.run([exe,"-I","-B","-X","utf8",ROOT/"adapters/engineering"/(cmd+".py"),work],check=True,timeout=1500)
    verified=json.loads((work/"verified.json").read_bytes())["outputs"]
    with ZipFile(out/(group+".zip"),"x",compression=ZIP_DEFLATED) as archive:
        archive.write(work/"verified.json","verified.json")
        archive.write(work/"reports/team.rdl","team.rdl")
        archive.write(work/"pipelines/build.json","pipeline.json")
        for rev in sources:
            for f in sorted((work/"observations"/rev).iterdir()):
                archive.write(f,rev+"/"+f.name)
    return verified


def run(out,validator):
    out.mkdir(parents=True,exist_ok=False)
    with TemporaryDirectory(prefix="eaief-report-matrix-") as tmp,ThreadPoolExecutor(max_workers=3) as pool:
        jobs=[pool.submit(batch,n,10,Path(tmp),out,validator) for n in (1,11,21)]
        groups=[j.result() for j in jobs]
    rows={k:v for group in groups for k,v in group.items()}
    versions={k.split("/")[0] for k in rows}
    assert len(versions)==30 and len(rows)==60 and len({r["source_watermark"] for r in rows.values()})==30
    assert len({r["dbt_invocation"] for r in rows.values()})==30
    assert all(rows[v+"/A"]["rows"][-1][1]==350+int(v[1:]) and rows[v+"/B"]["rows"][-1][1]==450 for v in versions)
    doc=dict(scope="Native SQLite to dbt/DuckDB build, RDL/ReportViewer and independent original-source/workbook readback.",
             rounds=len(versions),team_workbooks=len(rows),dbt_outcomes=9*len(versions),distinct_source_watermarks=30,
             mismatched_keyed_datasets=0,artifacts={f.name:digest(f) for f in sorted(out.glob("*.zip"))},outputs=rows,
             field_dependencies=["OneLake","Fabric Warehouse","hosted SSRS","external CI identity","authorized site activation and rollback"])
    (out/"manifest.json").write_text(json.dumps(doc,indent=2),"utf8")
    print(len(versions),len(rows),flush=True)


if __name__=="__main__":run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
