"""Independently exercise the CAP-04 build through its authenticated workspace on fresh synthetic orders."""
from argparse import Namespace
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
import sqlite3
import sys
from tempfile import TemporaryDirectory,gettempdir

ROOT=Path(__file__).resolve().parents[4]
BUILD=ROOT/"integrations/20261126/W12-T08-context-v2"
sys.path.insert(0,str(BUILD))


def packed(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()


def run(output, validator):
    import launch
    lock=launch.verify()
    initial_build=sha256((BUILD/"build.json").read_bytes()).hexdigest()
    from adapters.agent.reference.session_store import decode
    from eaief.ui.__main__ import http
    from overlay import provisions
    output.mkdir(parents=True,exist_ok=False)
    def record(name,obj):
        (output/(name+".json")).write_bytes((json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode())
    checks=[]
    def check(label,actual,expected):
        checks.append({"check":label,"actual":actual,"expected":expected})
        record("checks",checks)
        if packed(actual)!=packed(expected):raise ValueError(label)
    inputs={}
    sample=json.loads((BUILD/"sample.json").read_bytes())
    for case in ("ordinary","tight","missing","different"):
        task="independent-"+case
        source=dict(sample,scenario=task,baseline={"demand":61,"capacity":44},budget=7,
                    counterevidence={"demand":47,"capacity":44},options=[
                        {"id":"shift-one","units":2,"unit_cost":3,"unit_capacity":4},
                        {"id":"shift-two","units":3,"unit_cost":3,"unit_capacity":5}])
        if case=="tight":source["budget"]=0
        if case=="missing":del source["budget"]
        gold=dict(initial_unmet=17,counterevidence_unmet=3,causal_claim="unsupported",options={
            "shift-one":dict(cost=6,extra_capacity=8,remaining_unmet=9,feasible=case=="ordinary" or case=="different"),
            "shift-two":dict(cost=9,extra_capacity=15,remaining_unmet=2,feasible=False)})
        if case=="different":gold["options"]["shift-two"]["cost"]=10
        inputs[task]=dict(source=source,gold=gold)
    record("registered-inputs",inputs)
    temp=Path(gettempdir())
    with TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        folder=Path(scratch)
        path=folder/"native.sqlite"
        provisions(path,(BUILD/"sample.json").read_bytes())
        with closing(sqlite3.connect(path)) as writer,writer:
            for task,pair in inputs.items():
                raw=packed(pair["source"])
                keys=("site_east","resource-requester",task)
                writer.execute("INSERT INTO current_sources VALUES (?,?,?,1,?)",(*keys,raw))
                writer.execute("INSERT INTO resource_oracles VALUES (?,?,?,?,?)",(*keys,sha256(raw).hexdigest(),packed(pair["gold"])))
        args=Namespace(inputs=ROOT/".runtime/verified",pg_bin=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
                       query_python=temp/"e3q11a/dbt/python.exe",dbt_python=temp/"e3q11c/dbt/python.exe",validator_python=validator,
                       packages=temp/"eaief_e2_reportviewer_packages",schemas=temp/"eaief-e3-rdl-schema-1125",
                       session_file=folder/"session",source_db=path,port=0)
        with launch.workspace(args):
            session=decode(args.session_file.read_bytes())
            actor=session["actors"]["resource-requester"]
            def request(view,body=None):
                code,raw,_=http(session["port"],actor,"/api/views/"+view,body)
                return code,json.loads(raw)
            left={row["id"]:row for row in request("U01")[1]["items"]}
            right={row["id"]:row for row in request("U05")[1]["items"]}
            def impact(task):
                return request("U05",dict(operation="impact",record_id=task,revision=left[task]["revision"],parameters={}))
            for task,pair in inputs.items():
                pin=sha256(packed(pair["source"])).hexdigest()
                check(task+" same U01/U05 revision",left[task]["revision"],right[task]["revision"])
                code,reply=impact(task)
                record(task,reply)
                check(task+" HTTP",code,200)
                summary=reply["result"]["summary"]
                chain=summary["context_chain"]
                check(task+" same source and task",[chain["source_sha256"],chain["task_id"]],[pin,task])
                check(task+" staffing decision and generation disabled",[chain["staffing_authorized"],chain["model_inference"]],[False,False])
                for k in ("shift-one","shift-two"):
                    row=summary["options"][k]
                    expected=deepcopy(pair["gold"]["options"][k])
                    if task.endswith("different") and k=="shift-two":expected["cost"]=9
                    if task.endswith("missing"):expected["feasible"]=None
                    check(task+" "+k,{f:row[f] for f in expected},expected)
                if task.endswith(("ordinary","tight")):
                    check(task+" descriptive gate permits human comparison",chain["status"],"pending_human_decision")
                    keys=[chain[v]["receipt"]["body_sha256"] for v in ("v1","v2")]
                    check(task+" distinct delivery receipts",len(set(keys)),2)
                    check(task+" receiver hashes",keys,[chain[v]["receipt"]["observed"]["sha256"] for v in ("v1","v2")])
                    check(task+" exact repeat",impact(task)[1],reply)
                    authority=chain["gap_authority"]["current"]
                    policy=authority["policy"]
                    check(task+" frozen version and source authorization generation",
                          [policy["business_version"],policy["acl_epoch"]],["SIM-v1",4])
                    gaps=authority["unresolved"]
                    check(task+" retained staffing source gaps",len(gaps),2)
                    check(task+" each gap resolves to the staffing report",
                          all(g["receipt_id"]==chain["staffing_gate"]["receipt_id"] for g in gaps),True)
                    for version in ("v1","v2"):
                        ctx=chain[version]["context"]
                        check(task+" "+version+" pins current unresolved references",
                              ctx["unresolved_gap_refs"],[g["reference"] for g in gaps])
                        check(task+" "+version+" exact business version",ctx["policy_epoch"],"SIM-v1")
                        check(task+" "+version+" gap identity and actor-visible content",all(
                            g["reference"]["kind"]=="gap" and g["reference"]["tenant"]==ctx["tenant"] and
                            g["reference"]["id"] in chain[version]["prompt"] for g in gaps),True)
                else:
                    check(task+" no model-input delivery",chain["receipts"],[])
                    check(task+" explicit gap or failed validation",chain["status"]=="pending_human_decision",False)
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as reader:
                for task,pair in inputs.items():
                    body,=reader.execute("SELECT body FROM current_sources WHERE task=?",(task,)).fetchone()
                    check(task+" original source unchanged",sha256(body).hexdigest(),sha256(packed(pair["source"])).hexdigest())
            with closing(sqlite3.connect(path)) as writer,writer:
                writer.execute("UPDATE current_sources SET enabled=0 WHERE task='independent-ordinary'")
            check("withdrawn comparison blocked",impact("independent-ordinary")[0],403)
            with closing(sqlite3.connect(path)) as writer,writer:
                writer.execute("UPDATE resource_context_policy SET enabled=0 WHERE capability='CAP-04'")
            check("policy withdrawn for still active source",impact("independent-tight")[0],403)
    check("same build at start and finish",sha256((BUILD/"build.json").read_bytes()).hexdigest(),initial_build)
    check("same archive at start and finish",sha256((BUILD/"overlay.zip").read_bytes()).hexdigest(),lock["archive_sha256"])
    print(len(checks),initial_build)


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
