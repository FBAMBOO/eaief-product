"""Rerun the reviewed dbt SQL and render a new ReportViewer workbook for every T03 matrix cell."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED
import duckdb

sys.path.insert(0,str(Path(__file__).resolve().parent))
from matrix_cells import ROOT,INPUT,TEMP,inventory,pin
sys.path.insert(0,str(ROOT))
from runpy import run_path
NUGET=run_path(str(ROOT/"adapters/engineering/build.py"))["NUGET"]

def run(out,tmp):
    cells=inventory("T03")
    spec=ROOT/"evidence/W12-T07/attempt-003"
    frozen=json.loads((spec/"manifest.json").read_bytes())["raw"]
    folder=spec/"deliverable/observations/v1"
    def artifact(p):
        raw=p.read_bytes()
        assert pin(raw)==frozen[p.relative_to(spec).as_posix()]
        return raw
    files=json.loads(artifact(folder/"manifest.json"))
    model,=[n for n in files["nodes"].values() if n["resource_type"]=="model"]
    compiled=model["compiled_code"]
    assert files["metadata"]["invocation_id"]==json.loads(artifact(folder/"run_results.json"))["metadata"]["invocation_id"]
    original=artifact(folder/"source.json");source=json.loads(original)
    rdl=spec/"deliverable/reports/team.rdl";rdl_hash=pin(artifact(rdl))
    template=INPUT/"E2/reporting/bridge/BridgeRenderer.cs"
    pins=json.loads((ROOT/"adapters/engineering/inputs.json").read_bytes())
    assert pin(template.read_bytes())==pins[template.relative_to(INPUT).as_posix()]
    for package,expected in NUGET.items():
        p=TEMP/"eaief_e2_reportviewer_packages"/package
        assert pin(p.read_bytes())==expected
        with ZipFile(p) as z:
            for entry in z.namelist():
                if entry.startswith("lib/net40/") and entry.count("/")==2 and entry.endswith(".dll") and ".resources." not in entry:
                    (tmp/Path(entry).name).write_bytes(z.read(entry))
    csc=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    assert pin(csc.read_bytes())=="46809206887326d2d24db1eff1f3064de972c3451abe766b49111450a5e08e00"
    renderer=tmp/"render.exe"
    subprocess.run([csc,"/nologo","/target:exe","/platform:x64","/out:"+str(renderer),"/reference:"+str(tmp/"Microsoft.ReportViewer.WinForms.dll"),
                   "/reference:System.Data.dll","/reference:System.Windows.Forms.dll",template],cwd=tmp,check=True)
    shapes={"work_fact":"work_id VARCHAR,employee_id VARCHAR,work_date DATE,work_mode VARCHAR,units INTEGER",
            "time_fact":"time_id VARCHAR,employee_id VARCHAR,work_date DATE,work_mode VARCHAR,hours DOUBLE",
            "employee_dim":"employee_id VARCHAR,team VARCHAR,valid_from DATE,valid_until DATE"}
    warehouse=tmp/"v1.duckdb"
    with closing(duckdb.connect(str(warehouse))) as db:
        db.execute("CREATE SCHEMA approved")
        for t,shape in shapes.items():
            db.execute("CREATE TABLE approved."+t+"("+shape+")")
            db.executemany("INSERT INTO approved."+t+" VALUES ("+",".join("?" for _ in shape.split(","))+")",source[t])
    gold=defaultdict(int)
    for _,employee,day,mode,units in source["work_fact"]:
        if mode=="production" and day[8:]<="20" and day[:7] in ("2026-10","2026-11"):
            team,=[team for emp,team,start,end in source["employee_dim"] if emp==employee and start<=day<end]
            gold[(team,day[:7])]+=units
    def render_job(indexed):
        i,cell=indexed
        team=("A","B")[i%2]
        with closing(duckdb.connect(str(warehouse),read_only=True)) as db:
            rows=db.execute("SELECT employee_id,work_date,team,units,hours FROM ("+compiled+") model ORDER BY 1,2").fetchall()
        assert len(rows)==len({(r[0],r[1]) for r in rows})
        month=defaultdict(int)
        for _,date,t,u,h in rows:
            if t==team and date.day<=20 and str(date)[:7] in ("2026-10","2026-11"):month[str(date)[:7]]+=int(u)
        assert dict(month)=={m:val for (t,m),val in gold.items() if t==team}
        sub=tmp/cell["cell"];sub.mkdir();tab=sub/"data.tsv"
        tab.write_text("Team\tItem\tUnits\n"+"".join(f"{team}\t{m}\t{n}\n" for m,n in sorted(month.items())),"utf8")
        target=sub/"report.xlsx"
        subprocess.run([renderer,rdl,tab,team,"EXCELOPENXML",target,"TeamRows"],capture_output=True,cwd=tmp,check=True,timeout=90)
        with ZipFile(target) as z:
            assert z.testzip() is None
            xml=ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        body=[[val.text for val in row.iter() if val.tag.split("}")[-1] in ("t","v")] for row in xml.findall(".//{*}row")]
        body=[r for r in body if r]
        assert body==[[f"Team {team} | Count {len(month)} | Total {sum(month.values())}"],*[[m,str(v)] for m,v in sorted(month.items())]]
        return cell|dict(artifact=cell["cell"]+".xlsx",workbook_sha256=pin(target.read_bytes()),source_watermark=pin(original),
                         compiled_sql_sha256=pin(compiled.encode()),rdl_sha256=rdl_hash,dbt_invocation=files["metadata"]["invocation_id"],
                         grain="employee/day",native_rows=len(rows),team=team,sheet=body,release="no release operation")
    with ThreadPoolExecutor(max_workers=3) as pool:result=list(pool.map(render_job,enumerate(cells)))
    with ZipFile(out/"workbooks.zip","x",compression=ZIP_DEFLATED) as archive:
        for row in result:archive.write(tmp/row["cell"]/"report.xlsx",row["artifact"])
    (out/"manifest.json").write_text(json.dumps(dict(task="T03",rows=result,case="CASE-03",cell_count=len(result),environment="LOCAL_SIM",formal_acceptance=None,
        reuse="F4 reviewed source v1, compiled dbt SQL and RDL. Each cell executed SQL, rendered its own workbook and reconciled its contents to original source keys."),indent=2),"utf8")
    print("T03",len(result))

if __name__=="__main__":
    out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=False)
    with TemporaryDirectory(prefix="eaief-matrix-reports-") as tmp:run(out,Path(tmp))
