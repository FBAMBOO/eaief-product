"""Independent AC04 time-boundary closure over the same candidate's four original source experiments."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_catalog_cases as catalog
from verify_system_acceptance_common import ROOT,OUT,checked,classify,read,ref,save

def verify():
    previous=catalog.verify(); prior=read(checked(previous))
    d=OUT.parent/"acceptance/time-boundary/run-001"
    reg,end=ref(d/"registration.json"),ref(d/"end.json")
    p,e=read(checked(reg)),read(checked(end)); raw=ref(d/"native.json");a=read(checked(raw))
    assert p["candidate"]==prior["run_binding"]["candidate"] and e["registration"]==reg
    assert a["as_of"]==[9,10,19,20] and a["known_at"]==5
    assert [(x["status"],x.get("version"),x.get("value")) for x in a["records"]]==[("fact",1,7),("fact",2,9),("fact",2,9),("unavailable",None,None)]
    for instant,r in zip(a["as_of"][:3],a["records"]):
        assert r["valid_from"]<=instant<r["valid_until"] and r["known"]<=a["known_at"]
        assert r["evidence"]["version"]==r["version"] and r["id"]==a["entity"]
    b,c=a["before"],a["after"];atom=a["atom"]
    assert b["decision"]=="Ready" and c["decision"]=="Blocked" and a["measurement_now"]-a["evidence_observed"]==301
    assert b["results"][atom]["status"]=="satisfied" and c["results"][atom]["status"]=="stale" and a["receiver_calls"]==0
    for v in (b,c):assert v["binding"]["task"]==a["task"]
    previous_nodes=prior["nodes"]
    assert all(previous_nodes["SYS-T-AC04-"+s]["status"]=="PASS" for s in ("N","R"))
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    finding="Four native boundary reads returned 7,9,9,unavailable over two left-closed intervals. The same task's 301-second-old evidence against max age 300 became stale and blocked delivery (zero sends). Prior same-build independent observations cover conflict, pinned known-at, withdrawal, history and denied resend."
    for k in ["W12-A04","SIGN-AC04","SYS-T-AC04-P"]:classify(nodes,graph,k,"PASS",finding,raw)
    return save("catalog-ac04-closure-016-r2",dict(revision=p["revision"],candidate_sha256=prior["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["runner"],raw=e["raw"]+[previous]+prior["run_binding"]["raw"],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
