"""Recalculate ordinary source and platform tests at the exact installed package digest."""
from datetime import datetime
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,checked,read,ref,save
from verify_system_source import db_rows
from verify_system_platform import reports,hosts

def source(folder, plan, end):
    audit=read(checked(end["audit"])); assert set(audit["consumed"])==set(plan["limits"])
    assert all(v<=plan["limits"][k] for k,v in audit["consumed"].items())
    events=[read(checked(k)) for k in audit["raw"]]
    assert len(events)==len({e["action"] for e in events})==16
    assert all(end["started_at"]<=e["began"]<=e["ended"]<=end["ended_at"] for e in events)
    results=[e["response"] for e in events]; expected=plan["expected"]
    for i,name in ((2,"east_before"),(4,"west_before"),(7,"east_after_deletion"),(9,"west_after"),(12,"west_incomplete")):
        assert results[i-1]==expected[name]
    assert results[12]["status"]==expected["east_revoked"]
    assert [r["effect"] for r in results[13:]]==expected["receipt_states"]
    observer=read(folder/"source-authority.json")
    assert observer["source_requests_after_ordinary_denial"]-observer["source_requests_at_revocation"]==expected["extra_calls_after_revoke"]==0
    assert observer["grants_withdrawn"]==1 and observer["endpoint"]["host"]=="127.0.0.1"
    changes=db_rows(next(folder.rglob("native.sqlite")),"SELECT cursor,tenant,id,version,kind,value FROM changes ORDER BY cursor")
    signals=db_rows(next(folder.rglob("receiver.sqlite")),"SELECT * FROM observations")
    assert changes==observer["native_changes"] and len(changes)==4
    assert len(signals)==expected["unique_actual_reads"]==1 and signals==read(folder/"receiver-authority.json")["after"]
    delay=(datetime.fromisoformat(events[12]["ended"])-datetime.fromisoformat(events[12]["began"])).total_seconds()*1000
    return {"CHECK-P02":dict(status="PARTIAL",criteria={
        "P02.1":"16 unique source operations across 2 scoped tenants; the ordinary reference read denied after withdrawal. Other write, publish and delivery routes are outside this run.",
        "P02.2":"The returned denial includes a reason and the observed interval.",
        "P02.3":f"Native requests stayed at {observer['source_requests_at_revocation']} after the denied read.",
        "P02.4":"4 source mutations reconciled with native durable state; one physical effect at checking receiver on the successful route.",
        "P02.5":f"Single blocked request latency {delay:.3f}ms; no full policy/route P95 estimate."})}

def verify(folder):
    folder=Path(folder).resolve()
    reg,end=ref(folder/"registration.json"),ref(folder/"end.json");p,e=read(checked(reg)),read(checked(end));candidate=read(OUT/"installed-reference.json")["candidate"]
    assert p["inputs"]["candidate"]==candidate and p["candidate"]==candidate["sha256"] and e["registration"]==reg
    assert p["created_at"]<=p["from"]<=e["started_at"]<=e["ended_at"]<=p["until"]
    assert read(checked(p["prior_protocol"]))["inputs"]["candidate"]["sha256"]!=p["candidate"]
    for item in p["inputs"].values(): checked(item)
    node=folder.parent.name
    if node=="CHECK-P02": nodes=source(folder,p,e)
    elif node=="W08-T03": nodes=reports(folder)
    elif node=="W11-T03": nodes=hosts(folder)
    else:raise ValueError("Unknown retest")
    raw=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file() and f.name not in ("registration.json","end.json")]
    return save("retest-016-r2-"+node,dict(revision=p["revision"],candidate_sha256=p["baseline_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=candidate,dataset=p["inputs"]["dataset"],runner=p["inputs"]["runner"],raw=raw,registered_at=p["created_at"],started_at=e["started_at"],ended_at=e["ended_at"],
                         window_sources=[reg,end],isolation=p["isolation"],data_origin=p["data_origin"])))

if __name__=="__main__":
    print(verify(Path(sys.argv[1])))
