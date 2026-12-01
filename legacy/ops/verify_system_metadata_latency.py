"""Recompute ordinary reference grant-withdrawal latency from native request times."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, ref, read, checked, classify, save


def verify():
    base = OUT.parent/"acceptance/ordinary-metadata-latency/run-001"
    reg, end = ref(base/"registration.json"), ref(base/"end.json")
    p, e = read(checked(reg)), read(checked(end))
    assert e["registration"] == reg and e["outcome"] == "OBSERVED"
    assert p["registered_at"] <= e["started_at"] <= e["ended_at"] <= p["until"]
    pin, = e["raw"]
    actual = read(checked(pin))
    assert [grant[:3] for grant in actual["source_grants"]] == [[1,True,True],[2,True,False]]
    tokens = {r["request"] for r in actual["service_audit"] if r["channel"] == "source" and r.get("result") == "authorized"}
    refused = [r for r in actual["service_audit"] if r["channel"] == "denial"]
    denied = {r["request"] for r in refused}
    assert len(denied) == len(refused) == 100 and len(tokens) == 100 and tokens.isdisjoint(denied)
    assert all(r["fields"] == 0 for r in refused) and len(actual["rows"]) == 200
    p95 = {}
    for index,phase in enumerate(("allowed","withdrawn")):
        rows = actual["rows"][100*index:100*(index+1)]
        for i,row in enumerate(rows):
            assert row["sequence"] == i and row["phase"] == phase and row["elapsed_ns"] > 0
            assert row["route"] == ("/metadata/handshake","/metadata/page")[i%2]
            if phase == "allowed":
                assert row["status"] == 200 and row["body"]["request"] in tokens
            else:
                assert row["status"] == 403 and row["body"] == {"status":"unavailable"}
        p95[phase] = sorted(r["elapsed_ns"] for r in rows)[94]/1_000_000
    assert p95 == actual["p95_ms"]
    graph = {n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes = {}
    for key in ("CHECK-P02","W12-A02"):
        classify(nodes, graph, key, "PARTIAL",
            f"One hundred ordinary scoped reads and one hundred after source withdrawal. Both metadata routes followed the source grant; 100 distinct denial audit identifiers, zero fields. Live P95 {p95['allowed']:.4f} ms and withdrawn P95 {p95['withdrawn']:.4f} ms against 50 ms. Specialized coverage of all required channels remains open.", pin)
    return save("ordinary-metadata-latency-018", dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["runner"],raw=e["raw"]+[p["fixture"]],
            registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],
            window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))


if __name__ == "__main__":
    print(verify())
