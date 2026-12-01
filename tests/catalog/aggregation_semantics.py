"""Check numeric equality, conflicting calculations and legacy relation facts on native source catalogs."""
from pathlib import Path
import json
import os
import sys
from tempfile import TemporaryDirectory,gettempdir

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/catalog")]
from eaief.catalog import Catalog
from eaief.relations import Relations
from source_fixture import claim,publish,provision

AVG="SELECT avg(1.0*units/hours) FROM source_rows"
SUM="SELECT 1.0*sum(units)/sum(hours) FROM source_rows"
CASES=[
    ("coincident",[(2,AVG),(2,SUM)],"conflict","incompatible"),
    ("different",[(4,AVG),(5,SUM)],"conflict","incompatible"),
    ("corroboration",[(5,SUM),(5,SUM)],"candidate","matching"),
    ("mixed",[(5,SUM),(5,None)],"conflict","unknown"),
    ("legacy-single",[(5,None)],"candidate","unknown"),
    ("legacy-two",[(5,None),(5,None)],"conflict","unknown"),
    ("explicit-blank",[(5," ")],"conflict","unknown"),
]
def run(out):
    out=Path(out);out.mkdir(parents=True,exist_ok=True);records=[]
    pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    with TemporaryDirectory(prefix="e3metric-",ignore_cleanup_errors=True) as tmp:
        root=Path(tmp).resolve()
        with provision(ROOT,ROOT/".runtime/verified",pg,root,mappings={"definition":"relation"}) as (clients,admin,observer,_):
            registry,store,refs=clients["site_east"]
            service=Relations({s:Catalog(store,registry,refs[s]) for s in ("file","sql")},root/"relations.sqlite","none")
            for name,items,expected,compatibility in CASES:
                outputs=[];terms=dict(name=name,unit="units/hour",grain="group-day",domain="Operations")
                for side,(value,formula) in zip(("file","sql"),items):
                    fact=dict(**terms,identity=dict(namespace="org",id=name),value=value)
                    if formula is not None:fact["aggregation_sql"]=formula
                    signed=claim(fact,1,1,end=40,field="definition");del signed["known_until"]
                    pin=publish(admin,"site_east",side,name,signed);service.observe(side,name,1)
                    found=observer.execute("select source_digest from eaief_catalog.source_evidence where source_key=%s and entity_id=%s",(side,name)).fetchone()[0]
                    assert pin==found
                    outputs.append(dict(source=side,root=pin,record=fact))
                actual=service.evaluate("business-"+name,name,terms["unit"],terms["grain"],terms["domain"],8,10)
                passed=(actual["status"]==expected and actual.get("aggregation_comparison")==compatibility and not actual["published"]
                        and sorted(x["root"] for x in outputs)==actual["roots"])
                records.append(dict(case=name,expected_status=expected,expected_aggregation=compatibility,sources=outputs,actual=actual,passed=passed))
            service.close()
    (out/"observations.json").write_text(json.dumps(records,ensure_ascii=False,indent=2),"utf8")
    return all(v["passed"] for v in records)
if __name__=="__main__":raise SystemExit(0 if run(sys.argv[1]) else 1)
