"""Read back both approved source versions and each rendered workbook in an independent process."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from lxml import etree
from openpyxl import load_workbook

def pin(path):return sha256(path.read_bytes()).hexdigest()


def main(out):
    job=json.loads((out/"job.json").read_bytes())
    teams=job.get("team_files",{"A":"A","B":"B"})
    versions=job.get("version_files",{k:k for k in job["sources"]})
    months=job.get("months",["2026-10","2026-11"])
    cutoff=job.get("cutoff",20)
    inputs=Path(job["verified"])
    script=inputs/"E3/schema/trial.py"
    if pin(script)!="d507889d841ec55e73f52de250588e9894e78dd576e5a5bdd844d5204e9c04db":raise ValueError("Schema validator digest")
    sys.path.insert(0,str(script.parent))
    import trial
    parser=etree.XMLParser(resolve_entities=False,no_network=True)
    schemas=[]
    for name,expected in trial.RESOURCE_LOCK.items():
        schema=Path(job["schemas"])/(trial.PREFIX+name)
        if pin(schema)!=expected:raise ValueError("Unqualified RDL schema")
        schemas.append(etree.XMLSchema(etree.parse(str(schema),parser)))
    rdl=out/"reports/team.rdl"
    if not trial.admitted(etree.parse(str(rdl),parser).getroot(),*schemas):raise ValueError("RDL structure mismatch")
    outputs={}
    for rev,source in job["sources"].items():
        folder=out/"observations"/versions[rev]
        run=json.loads((folder/"run_results.json").read_bytes())
        manifest=json.loads((folder/"manifest.json").read_bytes())
        expected={k:"pass" if n["resource_type"]=="test" else "success" for k,n in manifest["nodes"].items()
                  if n["package_name"]=="ei_sim" and n["resource_type"] in ("model","test")}
        if (len(expected)!=9 or expected!={r["unique_id"]:r["status"] for r in run["results"]}
            or manifest["metadata"]["invocation_id"]!=run["metadata"]["invocation_id"]):raise ValueError("Incomplete dbt tests")
        with closing(sqlite3.connect(Path(source["database"]).as_uri()+"?mode=ro",uri=True)) as db:
            db.execute("BEGIN")
            tables={name:db.execute("SELECT * FROM "+name+" ORDER BY rowid").fetchall() for name in ("work_fact","time_fact","employee_dim")}
            fingerprint=sha256(json.dumps(tables,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            if fingerprint!=source["watermark"] or fingerprint!=pin(folder/"source.json"):raise ValueError("Source changed after build")
            # This query uses original work keys, independent of the dbt model and of its time-fact join.
            keyed=db.execute("""SELECT w.work_id,w.employee_id,w.work_date,d.team,w.units
                FROM work_fact w JOIN employee_dim d ON w.employee_id=d.employee_id AND w.work_date>=d.valid_from AND w.work_date<d.valid_until
                WHERE w.work_mode='production' AND substr(w.work_date,1,7) IN (?,?) AND CAST(substr(w.work_date,9,2) AS integer)<=?
                ORDER BY w.work_id""",(*months,cutoff)).fetchall()
        if len({r[0] for r in keyed})!=len(keyed):raise ValueError("Ambiguous independent source keys")
        (folder/"gold-source-keys.json").write_text(json.dumps(keyed),encoding="utf8")
        for team,file in teams.items():
            lookup={}
            for _,_,day,t,units in keyed:
                if t==team:lookup[day[:7]]=lookup.get(day[:7],0)+units
            rows=[[m,v] for m,v in sorted(lookup.items())]
            table=folder/(file+".tsv")
            if table.read_text(encoding="utf8").splitlines()!=["Team\tItem\tUnits",*[f"{team}\t{m}\t{v}" for m,v in rows]]:
                raise ValueError("Dataset differs from independent source keys")
            artifact=folder/(file+".xlsx")
            book=load_workbook(artifact,read_only=True,data_only=True)
            try:actual=[[x for x in row if x is not None] for row in book.active.values]
            finally:book.close()
            if [r for r in actual if r]!=[[f"Team {team} | Count {len(rows)} | Total {sum(v for _,v in rows)}"],*rows]:
                raise ValueError("Workbook differs from independent keys or team")
            outputs[rev+"/"+team]=dict(path=artifact.relative_to(out).as_posix(),sha256=pin(artifact),dataset=pin(table),
                rdl=pin(rdl),source_watermark=fingerprint,source_keys=pin(folder/"gold-source-keys.json"),dbt_manifest=pin(folder/"manifest.json"),
                dbt_results=pin(folder/"run_results.json"),dbt_invocation=run["metadata"]["invocation_id"],parameter=team,rows=rows)
    (out/"verified.json").write_text(json.dumps(dict(status="pass",outputs=outputs),indent=2),encoding="utf8")


if __name__=="__main__":main(Path(sys.argv[1]).resolve())
