"""Verify the bounded typed query, every required field, and both embedded engines."""
from pathlib import Path
import hashlib
import json
import sys
from semantic_query import DEFINITION, run


def trial(inputs, dest):
    request = dict(DEFINITION, role="sim-a-reader", cutoff=20)
    gold = json.loads((inputs/"F11/input_v1/pilot/actual_run.json").read_bytes())
    expected = [list(r.values()) for r in gold["query_rows"]]
    observations = []
    for engine in ("duckdb","sqlite"):
        case = run(inputs,request,engine)
        observations.append({"case":engine+"-keyed", "result":case,
                             "passed":case["rows"]==expected and case["watermark"]==request["watermark"]})
        for field in request:
            partial = dict(request)
            partial.pop(field)
            actual = run(inputs,partial,engine)
            observations.append({"case":engine+"-missing-"+field, "result":actual, "passed":actual["executed"]==0})
        for field,value in (("source","unregistered"),("watermark","previous"),("dimension_matches",True),
                            ("cutoff",False),("role","unassigned"),("calendar","unknown")):
            actual=run(inputs,dict(request,**{field:value}),engine)
            observations.append({"case":engine+"-wrong-"+field,"result":actual,"passed":actual["executed"]==0})
    dest.mkdir(parents=True,exist_ok=False)
    (dest/"request.json").write_text(json.dumps(request,indent=2),encoding="utf8")
    raw = "".join(json.dumps(r)+"\n" for r in observations).encode()
    (dest/"checks.jsonl").write_bytes(raw)
    if not all(row["passed"] for row in observations):
        raise ValueError("Typed query failed")
    print(len(observations),hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    trial(*(Path(p).resolve() for p in sys.argv[1:]))
