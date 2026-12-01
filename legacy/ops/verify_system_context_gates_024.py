"""Reconcile actual stage rulings, scoped descriptive waivers and hard-atom deltas."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save
def verify():
    d=OUT.parent/"release-024/context-release-gates/run-001/gates/raw";links=[ref(d/x) for x in ("checks.json","native.json")];checks=read(d/"checks.json");raw=read(d/"native.json")
    assert len(checks)==42 and all(v["actual"]==v["expected"] and v["passed"] for v in checks)
    actual={v["test"]:v["actual"] for v in checks};gap=raw["hard_gap"]
    assert gap["impact"] and gap["owner"] and gap["resolution"]=="block_and_record_gap"
    assert actual["hard source absent"]=="Blocked" and actual["restored version reopens stage"]==["Ready",True] and actual["no model receiver calls while blocked"]==0
    assert actual["cycle"]==["Blocked","dependency_cycle"] and actual["unknown alternative"]==["Blocked","unresolved_dependency"] and actual["withdrawn evidence opens hard requirement on next read"]=="Blocked"
    report=raw["descriptive"]
    assert report["original_status"]=="incomplete" and report["allowed_operations"]==["describe"] and report["source_records"]
    assert actual["at exact waiver expiry"]=="Blocked" and actual["reopened original ref after expiry"] and actual["limited report refuses cause"] and actual["limited report refuses allocate"] and actual["no action/model effect during limited reports"]==0
    diff=raw["context_diff"];assert diff["previous"]["revision"]==1 and diff["current"]["revision"]==2
    changes=[x for x in diff["changes"] if x["reason"]=="version_replaced"];assert changes and all(x["previous"]["id"]==x["current"]["id"] and x["previous"]["revision"]!=x["current"]["revision"] for x in changes)
    assert actual["each required atom has pinned registered source and selection reason"]==2 and actual["complete scope, exact negation and revised unit survive compression"]==[True]*3
    assert actual["no receiver call after withdrawal or tight budget"]==0 and actual["required atoms exceeding budget cannot be sent"] and actual["old context refuses delivery after authoritative revision"]
    messages={"05":[("PASS","Missing hard source blocked, typed gap held owner/impact/remediation; no released report, restored evidence returned Ready."),("PARTIAL","Cycle, unresolved alternative and unknown condition blocked; this run did not submit the separate empty and missing-baseline original inputs."),("PASS","Lost previously qualifying evidence reopened the hard requirement, next decision Blocked; no receiver call.")],
              "06":[("PASS","Live scoped waiver preserved assumptions and native M05 references. Output was incomplete and its only permitted operation describe; causal/business actions refused."),("PASS","Withheld party authorization did not enable describe; authorized limited output denied cause and allocate, and retained unresolved original task."),("PASS","Exact waiver expiry blocked, old context reopening failed, and no action/model effect occurred.")],
              "08":[("PASS","Two pinned native references retained source scope, negation and revised unit; token input independently classified and unobservable fee not invented."),("PASS","Required atoms over budget rejected before egress, reconstructed rationale retained and native recipient count zero."),("PASS","Same source ID changed from revision one to two, diff records concrete replacement and invalidators, old delivery refused and receiver unchanged.")]}
    race=raw["process_budget_race"]["race"];crash=raw["process_budget_race"]["pre_settlement_death"];initial,repeat=raw["discovery"]
    assert initial["reason"]=="deadline" and repeat["reason"]=="repeat" and initial["used"]==repeat["used"] and len(initial["reads"])==1 and not repeat["reads"]
    assert {x["reason"] for x in race}=={"repeat","deadline"} and len({x["receipt"] for x in race})==1 and sum(len(x["reads"]) for x in race)==1
    assert crash["exit"]==23 and crash["pending"]["reserved"]["calls"]==1 and crash["resumed"]["reason"]=="repeat" and crash["resumed"]["used"]["calls"]==1
    messages["07"]=[("PASS","Actual deadline ended one charged query and retained the hard gap."),("PASS","Competing workers received one reservation and one original source read; repetition retained the unresolved gap."),("PASS","Crash exit 23 before settlement retained the single reserved query; restart could not repeat its effects or clear the unresolved stage.")]
    del messages["05"]
    base=d.parent.parent;end=ref(base/"execution.json");e=read(checked(end));reg=e["registration"];p=read(checked(reg));nodes={}
    assert p["candidate"]==e["candidate"]
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    import json,hashlib
    w=read(base/"withdrawal/raw/observations.json");edge=read(base/"time-boundary/native.json")
    assert w["received_before"]==w["received_after"]==len(w["received_digests"])==1 and w["history_after"]==w["original_history"]
    assert w["source_rows"]==[[False]] and set(w["old_context"])=={"reopen","deliver"} and w["task_recalculation"]["status"]=="blocked"
    assert edge["as_of"]==[9,10,19,20] and [r.get("version") for r in edge["records"]]==[1,2,2,None]
    assert edge["before"]["decision"]=="Ready" and edge["after"]["decision"]=="Blocked" and edge["measurement_now"]-edge["evidence_observed"]==301 and edge["receiver_calls"]==0
    temporal=read(base/"temporal-replay/native.json")
    native={(typ,version,ordinal):h for typ,version,ordinal,h in temporal["durable_source_versions"]}
    for name,pair in (("file",(21,24)),("sql",(11,13))):
        state=temporal["cases"][name];one,two,frozen=state["before"],state["after"],state["frozen"]
        assert (one["value"],two["value"])==pair and (one["known"],two["known"])==(1,12)
        assert one["evidence"]["sha256"]==native[name,1,1] and two["evidence"]["sha256"]==native[name,2,2]
        assert all(frozen[k]==v for k,v in one.items() if k!="snapshot") and state["edge"]["status"]=="unavailable"
    for k in ("catalog","epochs"):
        checks=read(base/k/"raw/checks.json")
        assert checks and all(v["actual"]==v["expected"] for v in checks)
    wire=read(base/"budget-delivery/raw/native.json");rec=wire["receipt"];raw=wire["native_receiver"]
    h=hashlib.sha256(json.dumps(raw["body"],sort_keys=True,separators=(",",":")).encode()).hexdigest()
    assert rec["body_sha256"]==raw["sha256"]==h and rec["response"]["tokens_evaluated"]==len(raw["body"]["prompt"]) and rec["response"]["stop"]
    assert rec["input_tokens"]==len(raw["body"]["prompt"])<=wire["visible"]["budget"]["input_tokens"]
    assert rec["output_cap"]==raw["body"]["n_predict"]==2 and not rec["response"]["truncated"] and len(wire["visible"]["pinned_refs"])>=2
    assert wire["refusal"]=="Insufficient or invalid context budget" and wire["after_tight_budget"]==1
    notes={"04":[("P","Source versions at times 9,10,19,20 selected 1,2,2 and absent; at age 301 the 300-second gate closed without a receiver contact."),("N","An authorized earlier delivery counted once; after the withdrawal both reopen and send failed, with one total receiver record and no change to the prior trace."),("R","Original-source watermarks 1 and 2 and the frozen recorded instant reproduced independent file and SQL values and version hashes.")],
           "08":[(suffix,msg) for suffix,(_,msg) in zip("PNR",messages["08"])]}
    for num,notes_by_case in notes.items():
        proof=ref(base/("time-boundary/native.json" if num=="04" else "budget-delivery/raw/native.json"))
        for suffix,msg in notes_by_case:classify(nodes,graph,"SYS-T-AC"+num+"-"+suffix,"PASS",msg,proof)
        for node in ("W12-A"+num,"SIGN-AC"+num):classify(nodes,graph,node,"PASS"," ".join(note for _,note in notes_by_case),proof)
    files=[ref(f) for f in base.rglob("*.json")]
    return save("context-gates-024",dict(revision="CR-F2-005",candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["data"],runner=p["runner"],raw=files,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation="Exact 024 reference package, local source authority and native model receiver.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
