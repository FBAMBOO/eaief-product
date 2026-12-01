"""Score the current two-task relation and waiver directly from its readbacks."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, ref, checked, read, save, classify


def verify(release):
    folder=OUT.parent/("release-"+release)/"scoped-task/run-001"
    reg,end=ref(folder/"protocol.json"),ref(folder/"end.json")
    p,e=read(checked(reg)),read(checked(end))
    assert e["case_exit"]==0 and e["gates"]=="OBSERVED" and e["registration"]==reg
    assert p["candidate"]==e["candidate"]==read(checked(p["installation"]))["candidate"]
    assert p["registered_at"]<=e["started_at"]<=e["ended_at"]
    for pin in e["raw"]+p["data"]:
        checked(pin)
    b,s=read(folder/"business.json"),read(folder/"separation.json")
    parent=b["parent_after"]
    assert parent==b["parent_after_description"] and (parent["state"],parent["stage"])==("partial","blocked")
    assert set(s["required"])=={"CAP-04:G2:capacity","CAP-04:G2:fairness"}
    assert all(b["parent"]["staffing_gate"]["results"][k]["status"]=="insufficient_evidence" for k in s["required"])
    assert b["execution_denial"]["status"]==s["child_denial"]==403 and s["child_tools"]==[] and s["source_effects"]==0
    assert s["final_source"]==b["after_description"] and set(map(tuple,b["initial_effect"]))<=set(map(tuple,s["final_source"]))
    assert json.loads(b["child"]["proposal"])["parent_task_ref"]==s["parent"]
    assert parent["id"]==s["parent"]["id"]!=b["child"]["id"] and parent["revision"]==s["parent"]["revision"]
    data,summary=b["child_data"],b["description"]
    unmet=max(0,data["baseline"]["demand"]-data["baseline"]["capacity"])
    assert summary["initial_unmet"]==unmet and summary["causal_claim"]=="unsupported"
    for op in data["options"]:
        cost=op["unit_cost"]*op["units"]
        capacity=op["unit_capacity"]*op["units"]
        assert summary["options"][op["id"]]==dict(cost=cost,extra_capacity=capacity,remaining_unmet=max(0,unmet-capacity),feasible=cost<=data["budget"])
    group=read(folder/"gates/end.json")
    assert group["registration"]==reg and group["candidate"]==p["candidate"] and group["status"]=="OBSERVED"
    rows=read(folder/"gates/raw/checks.json")
    assert len(rows)==42 and all(row["actual"]==row["expected"] and row["passed"] for row in rows)
    waived=[row["actual"] for row in rows if row["case"]=="T-AC06-P"]
    recovery=[row["actual"] for row in rows if row["case"]=="T-AC06-R"]
    assert ["incomplete",["describe"],[]] in waived and recovery==["Blocked",True,0]
    native=read(folder/"gates/raw/native.json")["descriptive"]
    assert native["allowed_operations"]==["describe"] and native["original_status"]=="incomplete"
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes={}
    classify(nodes,graph,"W12-F13","PASS","The installed parent's revision and unmet hard capacity/fairness conditions persisted. An explicitly linked, separately scoped child delivered both independently recalculated alternatives; neither task could execute. The same installation returned only descriptive authority under the live waiver, then blocked at expiry with zero downstream calls.",ref(folder/"business.json"))
    return save("scoped-task-"+release,dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["data"][0],runner=p["runner"],raw=e["raw"]+p["data"],
            registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],
            isolation="Isolated installed workspace, original waiver fixture, native read-only child and synthetic source",data_origin="SYNTHETIC")))


if __name__=="__main__":
    print(verify(sys.argv[1]))
