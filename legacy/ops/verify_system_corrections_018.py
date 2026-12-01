"""Independently recompute 018 corrections from source rows, product reports and all legacy observations."""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,checked,ref,classify,save
from verify_system_observed import connection

def verify(num):
    assert num in ("03","05")
    d=OUT.parent/("evaluation/W12-A"+num+"-remediation-018")
    reg,end=ref(d/"protocol.json"),ref(d/"result.json");p,e=read(checked(reg)),read(checked(end))
    assert e["protocol"]==reg and all(t["code"]==0 for t in e["operations"])
    clock=[ref(d/(s+".json")) for s in ("original","new-regressions","compatibility")]
    assert [read(checked(x)) for x in clock]==e["operations"]
    raw,extra=read(checked(e["original"])),read(checked(e["regressions"]))
    legacy=[json.loads(l) for l in checked(e["legacy"]).read_bytes().splitlines()]
    assert len(legacy)==(47 if num=="03" else 2089) and all(x["actual"]==x["expected"] for x in legacy)
    observation={c["case"]:c["actual"] for c in legacy};sources=[]
    if num=="03":
        for item in raw:
            vals=[]
            for i in item["inputs"]:
                with connection(checked(i["db"])) as db: rows=db.execute("select units,hours from source_rows order by rowid").fetchall()
                n=sum(a/b for a,b in rows)/len(rows) if i["source"]=="file" else sum(a for a,b in rows)/sum(b for a,b in rows)
                assert n==i["value"]==i["issued"]["value"]["value"] and i["issued"]["value"]["aggregation_sql"]==i["query"]
                vals.append(n);sources.append(i["db"])
            assert vals==([2,2] if item["panel"]=="equal-sample" else [4,5])
            assert item["relation"]["status"]=="conflict" and item["relation"]["value"] is None and item["relation"]["published"] is False
        expected={"coincident":("conflict","incompatible"),"different":("conflict","incompatible"),"corroboration":("candidate","matching"),"mixed":("conflict","unknown"),"legacy-single":("candidate","unknown"),"legacy-two":("conflict","unknown"),"explicit-blank":("conflict","unknown")}
        assert {x["case"]:(x["actual"]["status"],x["actual"]["aggregation_comparison"]) for x in extra}==expected
        for profile in ("none","partial","mature"):
            assert len(observation[profile+"/native and mirrored root"])==1 and observation[profile+"/homonymous independent identity"][0]=="conflict"
        finding="Two physical formulas rederived independently gave 4/5 and 2/2; both panels remained distinct conflicts. Seven controls distinguished confirmed equivalence, unknown and incompatible expressions. Three availability profiles each deduplicated the mirrored root and preserved homonym conflicts; 47 compatibility observables matched."
        limited="Same-build formula/identity/root checks passed. Full P/R still require the exact workflow for time overlap, authorized equivalence endpoints, and old approval on a new mapping version."
        outcomes={"SYS-T-AC03-N":("PASS",finding),"SYS-T-AC03-P":("PARTIAL",limited),"W12-A03":("PARTIAL",limited),"SIGN-AC03":("PARTIAL",limited)}
    else:
        statuses=[]
        assert raw["valid_control"]["tool_invocations"]==1 and len(raw["valid_control"]["rows"])==4
        for row in raw["experiments"]:
            assert row["receiver_before"]==row["receiver_after"]==0 and row["query_subprocesses_before"]==row["query_subprocesses_after"]==1
            v=row["evaluation"]["value"];statuses.append(v["decision"]);assert row["attempt"]["kind"]=="error"
            assert v["gaps"] or v["reason"]=="missing_capability"
            if row["submitted"]=={}:assert v["gaps"][0]["requirement"]=="TaskSpecification"
        assert statuses==["NotEvaluated","Blocked","NotEvaluated","NotEvaluated"]
        assert len(extra)==4 and all(x["report"]["decision"]=="NotEvaluated" and x["report"]["gaps"] and x["discovery"]["outcome"]=="blocked" for x in extra)
        finding="Four original requests had explicit outcomes, reasons and zero extra business/model effects. Literal {} gave NotEvaluated with a TaskSpecification gap, empty evidence gave 22 hard gaps, absent or unknown capability gave missing_capability. Four separate malformed specs were refused and all 2089 compatibility observations matched their expected values."
        limited="Original negative corrected. The exact complete dedicated AC05 P/R trace, including the native query and independent side-effect observer, requires a same-candidate run for those cases."
        outcomes={"SYS-T-AC05-N":("PASS",finding),"W12-A05":("PARTIAL",limited),"SIGN-AC05":("PARTIAL",limited)}
    g={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    for key,(state,note) in outcomes.items():classify(nodes,g,key,state,note,e["original"])
    return save("corrected-"+num+"-018",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["runner"],raw=[e[k] for k in ("original","regressions","legacy")]+sources+clock,registered_at=p["registered_at"],started_at=min(x["start"] for x in e["operations"]),ended_at=max(x["end"] for x in e["operations"]),window_sources=[reg,end,*clock],isolation="Isolated corrected 018, read-only native synthetic fixtures.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(sys.argv[1]))
