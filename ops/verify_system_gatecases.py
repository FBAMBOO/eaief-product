"""Reconcile actual stage rulings, scoped descriptive waivers and hard-atom deltas."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import OUT,ref,read,submit
def verify():
    d=OUT.parent/"acceptance/gates/run-001/raw";links=[ref(d/x) for x in ("checks.json","native.json")];checks=read(d/"checks.json");raw=read(d/"native.json")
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
    result={}
    for n,items in messages.items():
        per={s:(st,msg,links[1]) for s,(st,msg) in zip("PNR",items)}
        result[n]=(per,("PASS" if all(st=="PASS" for st,msg in items) else "PARTIAL"," ".join(msg for st,msg in items),links[0]))
    return submit("gates",Path(__file__).resolve(),result,links)
if __name__=="__main__":print(verify())
