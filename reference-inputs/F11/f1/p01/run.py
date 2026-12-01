"""Execute the isolated suite and retain the complete request corpus and version deltas."""
import argparse
from collections import Counter
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version
import io
import json
from pathlib import Path
import platform
import sqlite3
import sys
import unittest
from server import COMMANDS, DEFS, ROOT, WIRE, document

def h(p):
    return sha256(p.read_bytes()).hexdigest()

def save(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

def compat(out):
    old = document("input_v1/contracts/eaief.schema.json")["$defs"]
    result = []
    for name,before in old.items():
        after=DEFS[name]
        fields = sorted(set(before.get("properties",{}))|set(after.get("properties",{})))
        result.append({"definition":name,"unchanged":before==after,
                       "new_target":after.get("$ref"),"changes":[
            {"field":field,"v1":before.get("properties",{}).get(field),"v2":after.get("properties",{}).get(field),
             "required_before":field in before.get("required",[]),"required_after":field in after.get("required",[])}
            for field in fields if before.get("properties",{}).get(field)!=after.get("properties",{}).get(field)
            or (field in before.get("required",[]))!=(field in after.get("required",[]))],
            "object_rules_changed":{k:{"v1":before.get(k),"v2":after.get(k)} for k in ("$ref","allOf","oneOf","anyOf","additionalProperties")
                                    if before.get(k)!=after.get(k)}})
    old_api=document("input_v1/contracts/openapi.json")
    new_api=document("contracts/openapi.v2.json")
    routes=[]
    for path,operations in old_api["paths"].items():
        for method,op in operations.items():
            if method not in ["get","post","put","patch","delete"]:continue
            routes.append({"v1_path":path,"method":method,"v1_operation":op.get("operationId"),
                           "disposition":"offline quarantine only; old authority discarded" if method!="get"
                           else "requires explicit read adapter plus current resource authorization",
                           "same_path_in_new_contract":path in new_api["paths"]})
    save(out/"compatibility.json",{"wire":WIRE,"v1_records":result,"v1_api":routes,"new_definitions":sorted(set(DEFS)-set(old)),
        "RC1_to_RC2":"incompatible candidate; old version rejected at admission, see README.md",
        "legacy_demo":"version-info read only; no implicit data reads, admission, upgrades, or authority translation",
        "F2":"Implement selected bindings, authorized data read adapters, issuer and source version attestations; requalify client SDKs."})

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    import test_p01
    start=datetime.now(timezone.utc)
    stream=io.StringIO()
    with redirect_stdout(stream),redirect_stderr(stream):
        suite=unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent),pattern="test_*.py")
        run=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
    (args.out/"tests.txt").write_text(stream.getvalue(),encoding="utf-8")
    with (args.out/"requests.jsonl").open("w",encoding="utf-8") as raw:
        for item in test_p01.TRACE:
            raw.write(json.dumps(item,ensure_ascii=False,separators=(",",":"))+"\n")
    compat(args.out)
    trace=test_p01.TRACE
    status={"run_start_utc":start.isoformat(),"run_end_utc":datetime.now(timezone.utc).isoformat(),
            "wire":WIRE,"python":platform.python_version(),"platform":platform.platform(),"sqlite":sqlite3.sqlite_version,
            "packages":{n:version(n) for n in ("jsonschema","rfc8785","rfc3339-validator")},
            "OS_network":"loopback ephemeral TCP and synthetic SQLite in temporary directory",
            "seed":test_p01.SEED,"test_groups":run.testsRun,"failures":len(run.failures),"errors":len(run.errors),
            "role_matrix":dict(Counter(x["response_code"] for x in trace if x["case"]=="role_matrix")),
            "mutations":dict(Counter(x["response_code"] for x in trace if x["case"]=="seeded_mutation")),
            "recorded_requests":len(trace),"result":"PASS" if run.wasSuccessful() else "FAIL",
            "inputs_sha256":{p.relative_to(ROOT).as_posix():h(p) for p in
                sorted([*Path(__file__).parent.glob("*.py"),*(ROOT/"contracts").glob("*.json"),*(ROOT/"input_v1/contracts").glob("*.json")])
                if p.name not in ("requirement_profiles.json","security_boundaries.json")}}
    save(args.out/"summary.json",status)
    print(json.dumps(status|{"inputs_sha256":"see summary.json"},ensure_ascii=False))
    return int(not run.wasSuccessful())
if __name__=="__main__":sys.exit(main())

