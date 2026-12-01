"""Check rendered workbook values and versioned bindings outside the reporting process."""
import csv
import hashlib
import json
from pathlib import Path
import sys
from lxml import etree
from openpyxl import load_workbook
from report_pipeline import PLAN, compile_plan


def check(inputs, cache, run, out):
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    read=lambda p:json.loads(p.read_bytes())
    schema_dir=inputs/"E3/schema"
    sys.path.insert(0,str(schema_dir))
    import trial
    compiled=[]
    parser=etree.XMLParser(resolve_entities=False,no_network=True)
    for file,pin in trial.RESOURCE_LOCK.items():
        p=cache/(trial.PREFIX+file)
        if digest(p)!=pin:
            raise ValueError("Unqualified RDL schema")
        compiled.append(etree.XMLSchema(etree.parse(str(p),parser)))
    render=run/"render"
    observations=[]
    def record(label,actual,expected):
        observations.append(dict(case=label,expected=expected,actual=actual,passed=actual==expected))
    rdl=render/"team.rdl"
    record("unmodified publisher schemas",trial.admitted(etree.parse(str(rdl),parser).getroot(),*compiled),True)
    for rev in PLAN["watermarks"]:
        d=render/rev
        builds=read(d/"run_results.json")["results"]
        record(rev+" build and data tests",all(r["status"] in ("success","pass") for r in builds) and len(builds)>3,True)
        for team in PLAN["teams"]:
            bind=read(d/(team+"-binding.json"))
            table=d/(team+".tsv")
            with table.open(encoding="utf8",newline="") as f:
                data=list(csv.DictReader(f,delimiter="\t"))
            expected=[[r["Item"],int(r["Units"])] for r in data if r["Team"]==team]
            wb=load_workbook(d/(team+".xlsx"),read_only=True,data_only=True)
            try:
                actual=[[v for v in row if v is not None] for row in wb.active.values]
            finally:
                wb.close()
            record(rev+team+" workbook",[r for r in actual if r],
                   [[f"Team {team} | Count {len(expected)} | Total {sum(r[1] for r in expected)}"],*expected])
            snapshot=hashlib.sha256(json.dumps(read(d/"source.json"),sort_keys=True,separators=(",",":")).encode()).hexdigest()
            refs={"dataset":table,"rdl":rdl,"manifest":d/"manifest.json","results":d/"run_results.json","artifact":d/(team+".xlsx")}
            record(rev+team+" digests",all(bind[key]==digest(p) for key,p in refs.items()) and
                   (bind["watermark"],bind["actor_scope"],bind["source_snapshot"])==(rev,team,snapshot),True)
    record("two deployed source snapshots differ",read(render/"v1/A-binding.json")["source_snapshot"]!=
           read(render/"v2/A-binding.json")["source_snapshot"],True)
    for key,value in (("target","unknown"),("parameter","Team2"),("watermarks",["v2","v1"]),("teams",["C"])):
        try:
            compile_plan(dict(PLAN,**{key:value}))
        except ValueError:
            record("rejected "+key,True,True)
        else:
            record("rejected "+key,False,True)
    out.write_text(json.dumps(observations,indent=2),encoding="utf8")
    if not all(r["passed"] for r in observations):
        raise ValueError([r["case"] for r in observations if not r["passed"]])
    print(len(observations))


if __name__=="__main__":
    check(*(Path(p).resolve() for p in sys.argv[1:]))
