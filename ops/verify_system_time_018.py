"""Gather signed 018 source time, overlap, withdrawal, boundary and history observations."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,classify,save
import verify_system_temporal_cases as temporal

def verify():
    base=OUT.parent/"release-018";group=base/"cards/run-001";reg,end=ref(group/"protocol.json"),ref(group/"execution.json")
    p,e=read(checked(reg)),read(checked(end));assert e["candidate"]==p["candidate"] and e["registration"]==reg
    raw=[];prior=temporal.verify("018");raw.append(prior)
    for key in ("time-boundary","catalog","epochs"):
        sub=group/key;closed=ref(sub/"end.json");r=read(checked(closed));assert r["registration"]==reg and r["candidate"]==p["candidate"];raw.extend([closed,*r["raw"]])
    a=read(group/"time-boundary/native.json");t=read(group/"catalog/raw/native.json")["temporal"]
    assert a["as_of"]==[9,10,19,20] and [(w.get("version"),w.get("value")) for w in a["records"]]==[(1,7),(2,9),(2,9),(None,None)] and a["records"][-1]["status"]=="unavailable"
    for n,v in zip(a["as_of"][:3],a["records"]):assert v["valid_from"]<=n<v["valid_until"] and v["known"]<=a["known_at"]
    assert a["measurement_now"]-a["evidence_observed"]==301 and a["before"]["decision"]=="Ready" and a["after"]["results"][a["atom"]]["status"]=="stale" and a["after"]["decision"]=="Blocked" and a["receiver_calls"]==0
    assert (t["before"]["value"],t["overlap"]["status"],len(t["overlap"]["candidates"]),t["after"]["value"])==(7,"conflict",2,9)
    withdraw=base/"regression/run-001/A04";close=ref(withdraw/"end.json");w=read(checked(close));v=read(withdraw/"raw/observations.json")
    assert read(checked(w["registration"]))["candidate"]==p["candidate"];raw.extend([close,*w["files"]])
    assert v["received_before"]==v["received_after"]==len(v["received_digests"])==1 and v["history_after"]==v["original_history"] and v["source_rows"]==[[False]]
    assert set(v["old_context"])=={"reopen","deliver"} and v["task_recalculation"]["status"]=="blocked"
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    observed="018 source origins exposed adjacent half-open versions 7/9/9/unavailable, separate known-time and pinned historical versions, and two authoritative roots for a conflicting interval. TTL 301 on a 300-second limit blocked with zero delivery. Withdrawal of previously delivered material denied resend and re-opening and the old digest/history remained available while reevaluation blocked."
    for k in ["W12-A04","SIGN-AC04","SYS-T-AC04-P","SYS-T-AC04-N","SYS-T-AC04-R"]:classify(nodes,graph,k,"PASS",observed,ref(group/"time-boundary/native.json"))
    original=read(checked(p["groups"]["time-boundary"]))
    return save("ac04-system-018",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=original["dataset"],runner=p["driver"],raw=raw,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation="018 isolated time, catalog and receiver observations.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
