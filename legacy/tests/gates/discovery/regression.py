"""Verify the disclosed, signed G1 regression cases independently of the unseen panel."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from observe import components, observe, pin, write_json

ORIGINALS={
    "E2/review/reasoning/inputs.json":"801de99aa5a1272d2c3ee5e7501aa9556ec996c93303360d2b55a6e355f49089",
    "E2/review/reasoning/gold.json":"a5b6b997eb44ae7ac34f97354ef324658872a7ae87fd3482cdf6028b9ccafac5",
    "E3/governance/G1/mixed.json":"ce173a2b8af4ef02753b6cc4520c160eaaca9be5ea5d8275d7a30174ed2af7b0",
}


def run(verified,out):
    for name,expected in ORIGINALS.items():
        if pin(verified/name)!=expected:
            raise ValueError("signed adjudication source changed: "+name)
    cases,gold,mixed=(json.loads((verified/name).read_bytes()) for name in ORIGINALS)
    expected={r["key"]:r for r in gold}
    rows=[]
    engine,explain=components(verified)
    for c in cases+[dict(c,key=f"mixed-{i+1}",action="issue",jurisdiction="s",catalog=[]) for i,c in enumerate(mixed["cases"])]:
        given=c["rules"]
        norm=dict(case_id=c["key"],profile="disclosed/G1",action=c["action"],jurisdiction=c["jurisdiction"],
                  first_rules=given[:1],supplemental_rules=given[1:],given_rules=given,facts=c["facts"],catalog=c["catalog"])
        output=observe(norm,engine,explain)
        ref=expected.get(c["key"],c.get("expected"))
        exact={key:ref[key] for key in ("required","disposition","supporting_fact_ids")}
        rows.append(dict(case_id=c["key"],first=output["first"],final=output["final"],given=output["given"],expected=exact,
                         classification=output["diagnostics"]["final"],passed=output["given"]==output["final"]==exact))
    out.mkdir(parents=True,exist_ok=False)
    write_json(out/"signed-regression.json",rows)
    write_json(out/"result.json",dict(disclosed_baseline=len(cases),mixed=len(mixed["cases"]),checks=len(rows),
             failed=[r["case_id"] for r in rows if not r["passed"]],declared_sources=ORIGINALS,scope="Signed disclosed G1/E2 regression."))
    if not all(r["passed"] for r in rows):raise AssertionError("signed adjudication mismatch")
    print("signed disclosed",len(rows))
if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))
