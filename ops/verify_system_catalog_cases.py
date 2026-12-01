"""Reconcile mapping, known-at correction and task-bound withdrawal observations from the same reference package."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save
def verify():
    base=OUT.parent/"acceptance";folders=[base/n/"run-001" for n in ("catalog","relations","epochs","context-withdrawal")]
    reg,end=ref(folders[-1]/"registration.json"),ref(folders[-1]/"end.json")
    p,r=read(checked(reg)),read(checked(end));materials=[]
    for f in folders:
        plan,run=read(f/"registration.json"),read(f/"end.json");assert plan["candidate"]==p["candidate"] and run["registration"]==ref(f/"registration.json")
        assert plan["registered_at"]<=run["started_at"]<=run["ended_at"]<=plan["until"]
        materials.extend(run["raw"]+[ref(f/"registration.json"),ref(f/"end.json")])
    assert all(checked(i) for i in materials)
    f=folders[0]/"raw";native=read(f/"native.json");original=read(f/"checks.json");assert len(original)==12 and all(v["actual"]==v["expected"] for v in original)
    t=native["temporal"];assert t["before"]["value"]==7 and t["overlap"]["status"]=="conflict" and len(t["overlap"]["candidates"])==2 and t["after"]["value"]==9
    assert native["mapping"]["original"]["status"]=="candidate" and native["mapping"]["after"]["status"]=="conflict" and len(native["mapping"]["after"]["roots"])>=2
    relations=[json.loads(x) for x in (folders[1]/"raw/checks.jsonl").read_bytes().splitlines()];assert len(relations)==47 and all(x["actual"]==x["expected"] for x in relations)
    relation={x["case"]:x["actual"] for x in relations}
    for k in ("none","partial","mature"):
        assert len(relation[k+"/native and mirrored root"])==1 and relation[k+"/homonymous independent identity"][0]=="conflict" and relation[k+"/persisted invalidation from current authorization"]
    epochs=read(folders[2]/"raw/checks.json");assert all(x["actual"]==x["expected"] for x in epochs)
    epoch={x["case"]:x["actual"] for x in epochs};assert epoch["before-correction"]==epoch["pinned-view"]=="old description" and epoch["at-correction"]=="corrected"
    d=read(folders[-1]/"observations.json")
    assert d["received_before"]==d["received_after"]==len(d["received_digests"])==1 and d["history_after"]==d["original_history"]
    assert d["source_rows"]==[[False]] and set(d["old_context"])=={"reopen","deliver"} and d["task_recalculation"]["status"]=="blocked"
    graph={x["id"]:x for x in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    source=ref(f/"native.json");rr=ref(folders[1]/"raw/checks.jsonl");tt=ref(folders[-1]/"observations.json")
    decisions={"03-P":("PARTIAL","Homonymous independent identities conflict; only authorized mappings disambiguate, three coverage profiles agree; independent numeric v1/v2 formula equivalence is not explicitly exercised.",rr),
               "03-N":("PARTIAL","One mirrored physical root and ambiguous homonyms verified, but an explicit mean-of-ratios versus ratio-of-sums equivalence proposal was not observed.",rr),
               "03-R":("PASS","Ordinary independent origin contained only original published mapping, old approval did not authorize revised endpoint entity and changed pair remained in conflict with two roots.",source),
               "04-P":("PARTIAL","Overlapping dual roots produced conflict; committed authorized correction changed 7 to 9 with preserved prior known-at. The named TTL expiry and exact end/start boundary were not both explicitly observed by these tests.",source),
               "04-N":("PASS","After one original native delivery the source was withdrawn, both old reads and sends refused, second task evaluation blocked, even the one historical receiver digest and event history stayed queryable; no new sends.",tt),
               "04-R":("PASS","Pinned historic view preserved original result across correction, later known-at returned corrected version; overlapping intervals showed conflict.",ref(folders[2]/"raw/checks.json"))}
    for key,(state,fact,link) in decisions.items():classify(nodes,graph,"SYS-T-AC"+key,state,fact,link)
    for num in ("03","04"):
        msg=" ".join(v[1] for k,v in decisions.items() if k.startswith(num))
        for key in ("W12-A"+num,"SIGN-AC"+num):classify(nodes,graph,key,"PARTIAL",msg,source)
    return save("catalog-016-r2",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["cards"],runner=p["runner"],raw=materials,registered_at=p["registered_at"],started_at=r["started_at"],ended_at=r["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
