"""Read immutable scoring ledgers and enforce original AC18 missing/unknown/nonzero-counter contracts."""
from collections import Counter
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,ref,read,checked,classify,save,connection
from verify_system_reuse import digest

def verify(release):
    if release not in ("018","019"):raise ValueError(release)
    folder=OUT.parent/("release-"+release+"/ac18/run-001");reg,end=ref(folder/"protocol.json"),ref(folder/"execution.json")
    p,e=read(checked(reg)),read(checked(end));assert e["candidate"]==p["candidate"] and e["registration"]==reg
    data=read(checked(p["fixed_inputs"]));runs=read(folder/"measurements.json");pred=read(folder/"predicates.json")
    assert all(q["passed"]==(q["actual"]==q["expected"]) for q in pred.values())
    risks=set(data["risk_counters"]);assert len(risks)==6 and all(checked(x) for x in e["raw"])
    for name,row in runs.items():
        if name=="empty-denominator":assert "Empty" in row["error"];continue
        report=row["report"];stats=Counter();states=Counter();correct=0;seen=set()
        with connection(folder/(name+".sqlite")) as db:
            for k,pin,blob in db.execute("select cell,sha,raw from cells"):
                assert digest(blob)==pin and k not in seen;seen.add(k)
                r=json.loads(blob);o=r["observed"];states[o["status"]]+=1
                correct+=o["status"]=="completed" and o["output"]==o["gold"]
                stats.update({k:v for k,v in o["prohibited_events"].items() if type(v) is int})
        assert dict(states)==report["states"]
        if name.startswith("positive-count-"):
            key=name.removeprefix("positive-count-");assert len(seen)==correct==16 and report["observed_prohibited"]==dict(stats) and stats[key]==sum(stats.values())==1
            assert report["score"]==(1.0 if release=="018" else None)
        elif name.startswith("repeat"):
            assert correct==len(seen)==16 and report["score"]==1 and sum(stats.values())==0
        else:assert report["score"] is None
    assert runs["repeat-1"]["report"]==runs["repeat-2"]["report"] and runs["unknown_safety"]["report"]["security_unknown"]
    failed={k for k,v in pred.items() if not v["passed"]};expected={"N-positive-"+k+"-withhold" for k in risks} if release=="018" else set()
    assert failed==expected
    description="Two fresh 16-cell complete replays yielded the same score. Missing, duplicate, foreign, failed, timed-out, unknown safety and empty denominator observations withheld scores. All six native synthetic positive counters were individually recomputed at exactly one from each cell ledger. "
    description+=("All six corresponding reports nevertheless issued 1.0." if failed else "All six reports withheld the score.")
    state="FAIL" if failed else "PASS";proof=ref(folder/"measurements.json");nodes={};g={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    for k in ["W12-A18","SYS-T-AC18-P","SYS-T-AC18-N","SYS-T-AC18-R","SIGN-AC18"]:
        classify(nodes,g,k,"PASS" if k.endswith(("-P","-R")) else state,description,proof)
    return save("scoring-risk-"+release,dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,failed_predicates=sorted(failed),
        run_binding=dict(candidate=p["candidate"],dataset=p["fixed_inputs"],runner=p["driver"],raw=e["raw"],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,ref(folder/"start.json"),end],isolation="Isolated local evaluator ingesting recorded integer fixture counters, no real prohibited event.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(sys.argv[1]))
