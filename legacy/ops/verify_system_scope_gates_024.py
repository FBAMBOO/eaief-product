"""Reconcile actual stage rulings, scoped descriptive waivers and hard-atom deltas."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save
def verify():
    d=OUT.parent/"release-024/scoped-task/run-001/gates/raw";links=[ref(d/x) for x in ("checks.json","native.json")];checks=read(d/"checks.json");raw=read(d/"native.json")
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
    del messages["05"];del messages["08"]
    end=ref(d.parent/"end.json");e=read(checked(end));reg=e["registration"];p=read(checked(reg));nodes={}
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    for num,items in messages.items():
        for s,(state,observation) in zip("PNR",items):classify(nodes,graph,"SYS-T-AC"+num+"-"+s,state,observation,links[1])
        for node in ("W12-A"+num,"SIGN-AC"+num):classify(nodes,graph,node,"PASS"," ".join(text for _,text in items),links[0])
    data=read(checked(p["gate_protocol"]))["cards"]
    return save("scope-gates-024",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=data,runner=p["runner"],raw=e["raw"],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation="Registered isolated exact 024 package, native service queries and controlled receiver.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
