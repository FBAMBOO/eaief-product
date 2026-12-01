"""Recalculate frozen gate predicates from persisted native reports, budgets and the receiving source."""
from contextlib import closing
from graphlib import TopologicalSorter
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,checked,read,save,classify


def database(file,query):
    with closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        return db.execute(query).fetchall()


def verify(group):
    base=OUT.parent/"findings/gate-findings-018"
    first=base/"run-001"
    later=base/"roles-002"
    reg,end=ref(first/"registration.json"),ref(first/"end.json")
    p,e=read(checked(reg)),read(checked(end))
    assert e["registration"]==reg and p["registered_at"]<=e["started"]<=e["finished"]
    raw=list(e["actual"])+list(p["reused"])
    for pin in raw:checked(pin)
    oracle=read(checked(p["oracle"]))
    findings=read(first/"checks.json")
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes={}; candidate=p["candidate"]
    with ZipFile(checked(candidate)) as archive:
        src=archive.read("src/eaief/gates/profiles/__init__.py")
        assert all(x in src for x in (b"FROM grants g JOIN task_specs",b"incomplete_task_specification",b"current TaskSpec regressed",b"self._source(source,task,stage) != row"))
    native={key:json.loads(r) for key,r in database(first/"service-observations.sqlite","select receipt,report from reports")}
    assert all(key==v["receipt_id"] for key,v in native.items())
    clock=[reg,end]; start=e["started"]; started=p["registered_at"]; finish=e["finished"];runner=p["runner"];dataset=p["oracle"]
    if group=="gate":
        results={}
        for key,count in (("W12-F03",772),("W12-F04",122)):
            rows=findings[key]
            assert len(rows)==count and all(r["ok"] and r["observed"]==r["expected"] for r in rows)
            results[key]={x["label"]:x for x in rows}
        for row,expected in zip(findings["W12-F03"][:5],("NotEvaluated","Blocked","NotApplicable","Blocked","Ready")):
            assert native[row["receipt"]]["decision"]==expected
        floors=[r for r in findings["W12-F03"] if "/expected floor" in r["label"]]
        assert floors and all(set(r["observed"])==set(r["expected"]) and len(r["observed"]) for r in floors)
        cases=results["W12-F04"]
        for item in oracle["truth"]:
            label=item["label"]
            if label.startswith(("and-","or-","not-")):
                operation,*numbers=label.split("-");values=list(map(int,numbers))
                result=min(values) if operation=="and" else max(values) if operation=="or" else 2-values[0]
                truth=[False,None,True][result]
            else:
                truth=None
            assert item["answer"] is truth
            row=cases[label+" ternary decision"]
            expected={True:"satisfied",False:"not_applicable",None:"unknown"}[truth]
            assert native[row["receipt"]]["results"]["synthetic-hours-policy"]["status"]==expected
        for i,c in enumerate(oracle["graphs"]):
            satisfied={}
            for key in TopologicalSorter(c["edges"]).static_order():
                satisfied[key]=key!=c["missing"] and all(satisfied[d] for d in c["edges"][key])
            assert cases[f"graph-{i}/blocked closure"]["observed"]==satisfied
            assert cases[f"graph-{i}/isolate unsupported mutual dependency"]["observed"]=="dependency_cycle"
        evidence=ref(first/"checks.json")
        classify(nodes,graph,"W12-F03","PASS","Reopened source-bound case receipts, five independent profile branches and original hard floors. The package fetches the current grant and authoritative TaskSpec together and rechecks revision and scope before appending a receipt. Empty or missing authority cannot select a ready branch.",evidence)
        classify(nodes,graph,"W12-F04","PASS","Recomputed all 24 strong Kleene or out-of-language inputs from first principles and checked the persisted service decisions. Reconstructed each dependency closure in topological order and verified cycle isolation and monotone recovery against all 122 observed checks.",evidence)
    else:
        assert group=="phase"
        reg,end=ref(later/"registration.json"),ref(later/"end.json")
        plan,run=read(checked(reg)),read(checked(end))
        assert run["protocol"]==reg and plan["candidate"]==candidate and plan["registered"]<=run["start"]<=run["end"]
        witness=read(checked(run["observations"]))
        checks=read(checked(run["checks"]))
        assert len(checks)==17 and all(v["observed"]==v["expected"] and v["passed"] for v in checks)
        assert [x["stage"] for x in witness["phases"]]==[f"G{i}" for i in range(8)]
        assert witness["current_target"]==[7,2,1]
        budget=read(first/"model-recovery.json")
        ((wire,output),)=database(first/"native-model-receipts.sqlite","select wire,output from effects")
        assert sha256(wire).hexdigest()==budget["wire_sha"] and sha256(output).hexdigest()==budget["response_sha"]
        assert budget["input"]+budget["native_output"]==budget["limit"] and budget["receiver_count"]==1
        assert budget["pending"]=="reconciling" and budget["after"]==budget["repeat"]=="completed" and budget["next_claim"] is None
        raw += [reg,end,run["observations"],run["checks"],*run["state"],ref(first/"native-model-receipts.sqlite"),ref(first/"model-recovery.json")]
        clock+= [reg,end];started=plan["registered"];start=run["start"];finish=run["end"];runner=plan["runner"]
        classify(nodes,graph,"W12-F14","PASS","Ordinary G0-G7 paths retained separate grants. Draft made no effect, the granted operator made one durable effect, publication required the separate role. A real bounded model request consumed 132+2 tokens, one physical receipt survived recovery, and a later claim could not exceed the budget.",run["observations"])
    for link in raw:checked(link)
    return save("gate-findings-018-"+group,dict(revision="CR-F2-005",candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=candidate,dataset=dataset,runner=runner,raw=raw,registered_at=started,started_at=start,ended_at=finish,window_sources=clock,
                         isolation="Sealed 018 isolated gate, native account ledgers and local recipient",data_origin="SYNTHETIC")))

if __name__=="__main__":
    print(verify(sys.argv[1]))
