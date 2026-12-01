"""Recompute raw queue statistics and reconcile graph, restore and profile evidence."""
from collections import defaultdict
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path
import sys


def run(inputs,evidence):
    dag=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    for suffix in ("T01","T02"):
        node="X-SCOPE-W13-"+suffix
        base=evidence/node
        spec=next(r["detail"] for r in dag["nodes"] if r["id"]==node)
        def parse(p):return json.loads((base/p).read_bytes())
        def lines(p):return [json.loads(s) for s in (base/p).read_bytes().splitlines()]
        def digest(path):return sha256(path.read_bytes()).hexdigest()
        schema=json.loads((inputs/"F11/contracts/deployment_profile.example.json").read_bytes())
        if suffix=="T01":
            folders=["attempt-001/profiles","attempt-003/lifecycle"]
            policies=parse("attempt-001/profiles/checks.json")
            observed=lines("attempt-003/lifecycle/observations.jsonl")
            receipts=lines("attempt-003/lifecycle/receiver.jsonl")
            assert len(policies)==45 and all(r["actual"]==r["expected"] for r in policies)
            assert all(r["passed"] for r in observed) and len(observed)==108
            assert {n for n,_,_ in receipts}=={"private","public","hybrid","local"} and len(receipts)==8
            subject=dict(profiles=4,baseline_decisions=len(policies),lifecycle_assertions=len(observed),
                         independently_observed_loopback_deliveries=receipts,
                         exact_scope="Four logical deployment profiles; local policy, configuration revision and independently observed loopback transaction only.",
                         limits="Public/private/hybrid zones are profile contracts. Physical isolation, managed KMS/IdP, cloud network and real rolling service fleet were not measured.")
            scripts=["profiles_trial.py"]
            baseline_scripts=["E1/labs/operations/profiles.py","E1/labs/operations/profiles.json"]
        else:
            folders=["attempt-001/graph","attempt-001/capacity","attempt-001/recovery","attempt-001/pg-restore"]
            cells=parse("attempt-001/graph/cells.json")
            groups=defaultdict(list)
            with gzip.open(base/"attempt-001/graph/requests.jsonl.gz","rt",encoding="utf8") as f:
                for line in f:
                    row=json.loads(line)
                    key=(row["objects"],row["edge_factor"],row["workers"])
                    assert row["source_id"]==(row["seq"]*1597)%key[0] and row["queue_ms"]<=row["total_ms"]
                    assert (row["neighbors"]==key[1] if row["status"]=="allow" else row["neighbors"]==0)
                    groups[key].append(row)
            for c in cells:
                key=(c["objects"],c["factor"],c["workers"])
                sample=groups[key]
                assert c["edges"]==key[0]*key[1] and len(sample)==c["samples"] and c["cpu_s"]>=0 and c["storage_bytes"]>0
                assert c["p95_ms"]==sorted(r["total_ms"] for r in sample)[math.ceil(len(sample)*.95)-1]
            assert len(groups)==len(cells)==27
            cap=parse("attempt-001/capacity/checks.json")
            assert all(r["incorrect"]==0 and r["effect_mismatches"]==0 and r["audits"]==r["expected"] for r in cap["states"])
            scales=parse("attempt-001/capacity/scale.json")
            assert {r["size"] for r in scales}=={1000,100000,1000000}
            recovery=parse("attempt-001/recovery/checks.json")
            pg=parse("attempt-001/pg-restore/results.json")
            assert recovery["candidate_failures"]==0 and recovery["negative_control_failures"]==2
            assert pg["match"] and all(r["passed"] for r in pg["checks"])
            assert pg["archive_sha256"]==digest(base/"attempt-001/pg-restore/synthetic_snapshot.dump")
            subject=dict(graph_cells=27,graph_requests=sum(map(len,groups.values())),graph_edges_max=max(c["edges"] for c in cells),
                         graph_p95_range_ms=[min(c["p95_ms"] for c in cells),max(c["p95_ms"] for c in cells)],
                         e3_reference_sizes=[1000,100000,1000000],audited_operations=sum(r["audits"] for r in cap["states"]),
                         local_steady_s=cap["elapsed_steady_s"],native_quarantine_restore_replay_ms=pg["native_restore_and_replay_ms"],
                         retained_source_ledger_entries=len(pg["journal"]),recovery_position_loss=0,candidate_limits=schema["slo_candidates"],
                         exact_scope="Local keyed reads and queued synthetic admissions; PG16.16 native restore and authority replay into a separate cluster.",
                         limits="Short steady-state sample. CPU cost can be below Windows process-clock resolution. Local restore time excludes regional provisioning. No elapsed RPO, site RTO/SLO or currency-rate estimate was measured.")
            scripts=["graph_capacity.py"]
            baseline_scripts=["E1/labs/operations/capacity.py","E1/labs/operations/pg_restore.py","E1/labs/operations/recovery.py"]
        subject.update(node_id=node,producer_id="Codex /root/platform",inputs={p:digest(inputs/p) for p in [*spec["inputs"],*baseline_scripts]},
                       sources={"experiments/W13/"+s:digest(Path(__file__).with_name(s)) for s in [*scripts,"seal.py"]},
                       evidence={f.relative_to(base).as_posix():digest(f) for p in folders for f in sorted((base/p).rglob("*")) if f.is_file()},
                       poc=spec["poc"],formal_acceptance=False,
                       alternatives="Original signed contracts contrasted against local independent command/source/sink observations; for capacity, measured thread vs worker topology and scoped restore controls.",
                       cost="CPU seconds, local storage and wall time; no external services, contracted enterprise rates unmeasured." if suffix=="T02" else "Local processes and disk only. Managed deployment licensing and rates require the chosen real provider.",
                       rollback="Ephemeral stores and clusters. Restore barrier replays current authority before any enabled fixture traffic.")
        target=base/"attempt-004"/"manifest.json"
        target.parent.mkdir(exist_ok=True)
        with target.open("x",encoding="utf8") as stream:json.dump(subject,stream,ensure_ascii=False,indent=2)
        print(node,digest(target))


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
