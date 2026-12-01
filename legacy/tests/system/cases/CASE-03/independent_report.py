"""Independently aggregate the two frozen source snapshots and read the four physical rendered workbooks."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[4]


def verify(attempt):
    manifest=json.loads((attempt/"manifest.json").read_bytes())
    for name,pin in manifest["raw"].items():
        assert sha256((attempt/name).read_bytes()).hexdigest()==pin, name
    results={}
    for version in ("v1","v2"):
        origin=ROOT/".runtime/verified/E3/integration/evidence-report-q11"/version/"source.json"
        data=json.loads(origin.read_bytes())
        by_team=defaultdict(lambda:defaultdict(int))
        physical_keys=set()
        for key,employee,day,mode,qty in data["work_fact"]:
            if mode!="production" or day<"2026-10-01" or day>="2026-12-01" or int(day[-2:])>20:
                continue
            assert key not in physical_keys
            physical_keys.add(key)
            team,=[t for e,t,a,b in data["employee_dim"] if e==employee and a<=day<b]
            by_team[team][day[:7]]+=qty
        assert set(by_team)=={"A","B"}
        directory=attempt/"deliverable"/"observations"/version
        for team,months in by_team.items():
            book=directory/(team+".xlsx")
            with ZipFile(book) as workbook:
                xml=ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
            rows=[["".join(c.itertext()) for c in r.findall("{*}c")] for r in xml.findall(".//{*}row")]
            assert [values for values in rows if values]==[[f"Team {team} | Count {len(months)} | Total {sum(months.values())}"],
                                                          *[[m,str(q)] for m,q in sorted(months.items())]]
            results[version+"/"+team]=dict(source_work_rows=len(physical_keys),months=months,rendered_sha256=sha256(book.read_bytes()).hexdigest())
        dbt=json.loads((directory/"run_results.json").read_bytes())
        assert dbt["results"] and all(r["status"] in ("success","pass") for r in dbt["results"])
    return results


if __name__=="__main__":
    print(json.dumps(verify(Path(sys.argv[1])),sort_keys=True))
