"""Verify the measured population independently and exercise the reducer on incomplete raw records."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import gzip
import json
import math
import shutil
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops/qualification"))
import benchmark


def run(inputs,source,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def test(name,actual,expected):
        checks.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
    records=defaultdict(list)
    with gzip.open(source/"graph/requests.jsonl.gz","rt") as data:
        for line in data:
            r=json.loads(line)
            records[r["objects"],r["edge_factor"],r["workers"]].append(r)
    totals=0
    for group in json.loads((source/"graph/cells.json").read_bytes()):
        objects,factor,width=[group[k] for k in ("objects","factor","workers")]
        rows=records[objects,factor,width]
        timings=sorted(r["total_ms"] for r in rows)
        totals+=len(rows)
        measured=[sum(r["status"]=="allow" for r in rows),len(rows),max(r["queue_ms"] for r in rows),
                  timings[math.ceil(.95*len(timings))-1]]
        test("native graph observations "+str([objects,factor,width]),measured,
             [group["allowed"],max(8,3*width),group["queue_max_ms"],group["p95_ms"]])
    test("raw graph requests",totals,1692)
    def corrupt(case,filename,edit):
        with TemporaryDirectory() as temp:
            copy=Path(temp)/"local"
            shutil.copytree(source,copy)
            path=copy/filename
            values=json.loads(path.read_bytes())
            edit(values)
            path.write_text(json.dumps(values),encoding="utf8")
            try:
                rebuilt=benchmark.report(inputs,copy)
            except (ValueError,KeyError,IndexError):
                accepted=False
            else:
                accepted=any(r["allowed"]<0 for r in rebuilt["graph"]) if filename.startswith("graph") else True
            test(case,accepted,False)
    corrupt("impossible allow count never published","graph/cells.json",lambda cells:cells[0].update(allowed=-1))
    corrupt("missing source authority audit aggregate withheld","capacity/checks.json",lambda document:document["states"].pop())
    (out/"checks.json").write_text(json.dumps(checks,indent=2),encoding="utf8")
    print(sum(c["passed"] for c in checks),len(checks))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
