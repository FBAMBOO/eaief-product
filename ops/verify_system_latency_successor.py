"""Compare ordinary metadata read and withdrawal independently for each later installation."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, ref, checked, read, save, classify


def verify(attempt):
    base=OUT.parent/"acceptance/ordinary-metadata-latency"/attempt
    reg,end=ref(base/"registration.json"),ref(base/"end.json")
    p,e=read(checked(reg)),read(checked(end))
    original=read(base.parent/"run-001/registration.json")
    assert all(p[k]==original[k] for k in ("fixture","dataset","standard","node","runner"))
    assert p["registered_at"]<=e["started_at"]<=e["ended_at"]<=p["until"] and e["registration"]==reg and e["outcome"]=="OBSERVED"
    raw,=e["raw"]
    obs=read(checked(raw))
    assert [x[:3] for x in obs["source_grants"]]==[[1,True,True],[2,True,False]]
    assert len(obs["rows"])==200
    latencies={}
    for index,phase in enumerate(("allowed","withdrawn")):
        rows=obs["rows"][index*100:(index+1)*100]
        assert [r["sequence"] for r in rows]==list(range(100))
        assert all(r["phase"]==phase and r["elapsed_ns"]>0 and r["route"]==("/metadata/handshake","/metadata/page")[i%2] for i,r in enumerate(rows))
        if phase=="allowed":
            valid={r["request"] for r in obs["service_audit"] if r["channel"]=="source" and r.get("result")=="authorized"}
            assert all(r["status"]==200 for r in rows) and len(valid)==100 and valid=={r["body"]["request"] for r in rows}
        else:
            assert all(r["status"]==403 and r["body"]=={"status":"unavailable"} for r in rows)
            denials=[r for r in obs["service_audit"] if r["channel"]=="denial"]
            assert len(denials)==len({r["request"] for r in denials})==100 and all(r["fields"]==0 for r in denials)
            assert valid.isdisjoint(r["request"] for r in denials)
        latencies[phase]=sorted(r["elapsed_ns"] for r in rows)[94]/1_000_000
    assert latencies==obs["p95_ms"]
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes={}
    for k in ("W12-A02","CHECK-P02"):
        classify(nodes,graph,k,"PARTIAL",f"Ordinary handshake and page routes served 100 authorized requests and withheld all fields on all 100 post-withdrawal requests. Each refusal has a distinct receipt. Nearest-rank P95 in milliseconds was {latencies}, against 50 ms. This does not measure all other channels in the original criterion.",raw)
    return save("metadata-latency-"+attempt,dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["runner"],raw=e["raw"]+[p["fixture"]],
            registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))


if __name__=="__main__":
    print(verify(sys.argv[1]))
