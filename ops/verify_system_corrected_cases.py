"""Independently join original positive, negative and regression evidence under one sealed 018 candidate."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_corrections_018 as formulas
import verify_system_corrected_floor as floors
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save

def verify(num):
    assert num in ("03","05")
    prior=formulas.verify("03") if num=="03" else floors.verify();old=read(checked(prior))
    d=OUT.parent/("evaluation/W12-A"+num+"-remediation-018/original-cases");reg,end=ref(d/"protocol.json"),ref(d/"result.json");p,e=read(checked(reg)),read(checked(end))
    assert e["protocol"]==reg and p["candidate"]==old["run_binding"]["candidate"] and old["nodes"]["SYS-T-AC"+num+"-N"]["status"]=="PASS"
    a,b,o=[read(checked(e[s])) for s in ("native","checks","extra")]
    assert len(b)==(12 if num=="03" else 42) and all(x["actual"]==x["expected"] for x in b)
    if num=="03":
        refs={r[0]+"/"+str(r[2]):r[4] for r in o["native_records"] if r[0]=="sql"}
        assert [(refs[k]["value"]["unit"],refs[k]["valid_from"],refs[k]["valid_until"]) for k in ("sql/1","sql/2")]==[("kg",0,10),("lb",10,40)]
        f=o["facts"]; assert set(o["historical"]["roots"])==set(o["former"]["roots"])=={f["left"],f["old"]}
        assert set(o["current_old_unit"]["roots"])=={f["left"]} and set(o["current_new_unit"]["roots"])=={f["new"]}
        assert [(r[0],r[2]) for r in o["knowledge_history"] if r[2]=="active"]==[(1,"active")]
        assert len(o["replay"])==2 and all(x["status"]=="denied" for x in o["replay"]) and a["temporal"]["overlap"]["status"]=="conflict"
        finding="Matched origins require explicit identity; the seven relation controls, three root-availability profiles, and historical mapping support the registered P/N conditions. Physical source version 1 was kg [0,10) and version 2 lb [10,40). Distinct unit queries each retain one appropriate root, historical queries retain both original roots, and old approval plus publish attempts failed. Only mapping v1 is active."
    else:
        assert o["received_before"]==o["received_after"]==len(o["received_digests"])==1 and o["source_rows"]==[[False]]
        assert o["history_after"]==o["original_history"] and set(o["old_context"])=={"reopen","deliver"} and o["task_recalculation"]["status"]=="blocked"
        tests={s["test"]:s["actual"] for s in b if s["case"].startswith("T-AC05")}
        assert tests["fully qualified comparison stage"]=="Ready" and tests["restored version reopens stage"]==["Ready",True] and tests["hard source absent"]=="Blocked"
        assert len(tests)==10 and tests["no model receiver calls while blocked"]==0
        finding="A missing hard source stopped the query, emitted reason/impact/owner/resolution, and restoration reopened the qualified stage. Cyclic or unknown alternatives remained blocked; a withdrawn source denied reopening and resend, retained prior history and left independently observed delivery count at one. Corrected original empty specification and baseline checks were independently verified in the same package."
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    for k in ("W12-A"+num,"SIGN-AC"+num,"SYS-T-AC"+num+"-P","SYS-T-AC"+num+"-R"):classify(nodes,graph,k,"PASS",finding,e["extra"])
    clock=[ref(d/f"{i}-operation.json") for i in range(len(e["operations"]))]
    assert [read(checked(t)) for t in clock]==e["operations"] and all(x["code"]==0 for x in e["operations"])
    return save("original-case-"+num+"-018",dict(revision=p["revision"],candidate_sha256=old["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["original_cases"],runner=p["runner"],raw=[prior,*old["run_binding"]["raw"],*(e[k] for k in ("native","checks","extra")),*clock],registered_at=p["registered_at"],started_at=min(x["start"] for x in e["operations"]),ended_at=max(x["end"] for x in e["operations"]),window_sources=[reg,end,*clock],isolation="Independent original AC profiles in the synthetic reference environment.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(sys.argv[1]))
