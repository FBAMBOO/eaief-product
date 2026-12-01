"""Independent all-row review of P01's role, route, version, idempotency and source-return boundaries."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

def one(path):return json.loads(path.read_bytes())
def rows(path):return [json.loads(i) for i in path.read_bytes().splitlines()]
def js(val):return json.dumps(val,sort_keys=True).encode()

def check_protocol(run,source):
    api=one(source/"contracts/openapi.v2.json")
    ops={v["operationId"]:(m.upper(),p,v) for p,verbs in api["paths"].items() for m,v in verbs.items() if isinstance(v,dict) and "operationId" in v}
    commands={k:v["x-eligible-roles"] for k,(verb,_,v) in ops.items() if verb=="POST"}
    roles=set().union(*map(set,commands.values()))|{"guest"}
    traffic=rows(run/"protocol/requests.jsonl")
    positives={(k,r) for k,eligible in commands.items() for r in eligible}
    def role_consistent(traffic):
        cells={}
        for row in traffic:
            if row["case"]!="role_matrix":continue
            role=row["role"]
            if not row["key"].endswith(role):return False
            op=row["key"][:-len(role)]
            if op not in commands or role not in roles or (op,role) in cells:return False
            cells[op,role]=row["response_code"]
        return set(cells)=={(op,r) for op in commands for r in roles} and all(v==(202 if k in positives else 403) for k,v in cells.items())
    assert role_consistent(traffic)
    prior=deepcopy(traffic)
    grant=next(v for v in prior if v["case"]=="role_matrix" and v["response_code"]==202)
    denied=next(v for v in prior if v["case"]=="role_matrix" and v["response_code"]==403)
    grant["response_code"],denied["response_code"]=403,202
    assert not role_consistent(prior)
    bad=[r for r in traffic if r["case"]=="seeded_mutation"]
    assert len(set(r["key"] for r in bad))==len(bad)==1000
    assert Counter(r["response_code"] for r in bad)=={422:800,403:200}
    same=[r for r in traffic if r["case"]=="same_key"]
    assert len(same)==24 and len({r["response"]["operation_id"] for r in same})==1
    assert set(r["response_code"] for r in same)=={202}
    old=one(run/"protocol/compatibility.json")
    v1=one(source/"input_v1/contracts/openapi.json")
    registered={(p,m):op["operationId"] for p,meth in v1["paths"].items() for m,op in meth.items() if isinstance(op,dict) and "operationId" in op}
    assert {(r["v1_path"],r["method"]):r["v1_operation"] for r in old["v1_api"]}==registered
    assert all(r["disposition"]==("offline quarantine only; old authority discarded" if r["method"]=="post" else "requires explicit read adapter plus current resource authorization") for r in old["v1_api"])
    defs=one(source/"input_v1/contracts/eaief.schema.json")["$defs"]
    v2=one(source/"contracts/eaief.v2.schema.json")["$defs"]
    assert {r["definition"]:r["unchanged"] for r in old["v1_records"]}=={name:before==v2[name] for name,before in defs.items()}
    sdk=rows(run/"product/compatibility.jsonl")
    receipts={r["operation"]:r for r in rows(run/"product/receipts.jsonl")}
    def routes_match(items):
        if set(r["operation"] for r in items)!=set(ops) or len(items)!=len(ops) or len(receipts)!=len(ops):return False
        for r in items:
            verb,path,definition=ops[r["operation"]];reply=receipts[r["operation"]]
            if ((r["verb"],r["path"],r["denied"],r["schema_status"],r["reply_sha256"]) !=
                (verb,"/v2"+path,reply["denied"],reply["status"],sha256(js(reply["reply"])).hexdigest())):return False
            if r["permission"]!=definition.get("x-required-permission") or r["roles"]!=definition.get("x-eligible-roles",[]):return False
        return True
    assert routes_match(sdk)
    for key,badval in (("path","/v2/nonexistent"),("roles",["unregistered"]),("permission","wrong"),("reply_sha256","f"*64)):
        edited=deepcopy(sdk);edited[0][key]=badval;assert not routes_match(edited)
    bodies=rows(run/"consumer/observations.jsonl")
    fixtures=[r for r in bodies if r["case"].startswith(("r3-rest-","signed-body-only-"))]
    assert {int(r["case"].rsplit("-",1)[1]) for r in fixtures}==set(range(464))
    assert sum(r["case"].startswith("r3-rest-") for r in fixtures)==216
    assert all(r["passed"] is True and js(r["actual"])==js(r["expected"]) for r in bodies)
    native_client=one(run/"node/node-sdk-results.json")
    assert len(native_client)==2*len(commands)==72
    assert {r["name"] for r in native_client}==set(commands)
    for name in commands:
        cases=[r for r in native_client if r["name"]==name]
        assert sorted(r["actual"]["status"] for r in cases)==[202,403]
        assert all(r["actual"]["status"]==(202 if r["role"] in commands[name] else 403) for r in cases)
    assert len({r["actual"]["payload"]["operation_id"] for r in native_client if r["actual"]["status"]==202})==36
    wire={}
    for name in ("fastapi","grpc"):
        transactions=rows(run/"wire"/(name+"-requests.jsonl"))
        assert len(transactions)==1896
        matrix=[dict(case="role_matrix",key=r["key"],role=r["actor"].removeprefix("sim:"),response_code=r["status"]) for r in transactions if r["case"]=="test_02_every_command_and_role"]
        assert role_consistent(matrix)
        invalid=[r for r in transactions if r["case"]=="test_04_seeded_mutations"]
        assert len({r["key"] for r in invalid})==1000 and Counter(r["status"] for r in invalid)=={422:800,403:200}
        wire[name]={k:dict(Counter(row["status"] for row in transactions if row["case"]==k)) for k in sorted({r["case"] for r in transactions})}
    assert wire["fastapi"]==wire["grpc"]
    vectors=rows(run/"wire/jcs.jsonl")
    assert len(vectors)==6 and all(v["python"]==v["node"] for v in vectors)
    native_wire=rows(run/"r3-live/balanced.jsonl")
    evolution=rows(run/"r3-live/evolution.jsonl")
    measures=one(run/"r3-live/metrics.json")
    bypair={}
    status={"new":202,"replay":202,"changed_body":409,"denied":403}
    for r in native_wire:
        case=(r["width"],r["round"],r["lane"],r["protocol"],r["scenario"])
        assert case not in bypair and r["status"]==r["expected"]==status[r["scenario"]]
        bypair[case]=r
    assert len(bypair)==432 and {r["protocol"] for r in native_wire}=={"http","grpc"}
    for (w,n,l,t,scenario),r in bypair.items():
        if scenario=="replay":
            fresh=bypair[(w,n-1,l,t,"new")]
            assert r["key"]==fresh["key"] and r["body"]["operation_id"]==fresh["body"]["operation_id"]
    assert len(evolution)==32 and len({(r["clientEd"],r["serverEd"],r["tag"]) for r in evolution})==32
    assert all(r["status"]==r["expected"] for r in evolution)
    assert measures["mTLS_reject_missing_cert"] and measures["db_operations"]==measures["db_outbox"]==130
    return dict(r3_native_calls=len(bypair),r3_version_cases=len(evolution),observed_r3_operations=measures["db_operations"],node_wire_calls=len(native_client),wire_transactions={name:1896 for name in wire},jcs_vectors=len(vectors),requests=len(traffic),role_cells=len(commands)*len(roles),permitted_role_cells=len(positives),invalid_cases=len(bad),idempotent_replies=len(same),
        legacy_operations=len(registered),legacy_records=len(defs),product_operations=len(sdk),native_r3_observations=len(bodies),legacy_bodies=len(fixtures),real_r3_rest=216,body_only=248,
        holdouts=["exchanged opposite roles preserving status frequencies","swapped SDK path","false role","wrong permission","nonmatching response digest"])

if __name__=="__main__":
    run,source=map(lambda p:Path(p).resolve(),sys.argv[1:])
    out=check_protocol(run,source)
    (run/"independent-matrix.json").write_text(json.dumps(out,indent=2),"utf8");print(out)
