"""Reconcile the 672 historical native control rows separately from business outputs."""
from collections import Counter
from datetime import datetime
import gzip
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, OUT, HISTORY, checked, digest, read, ref, save
import json

# Crosswalk for the actual raw checks in each archived group, against the original
# compound expected result (included verbatim in the report). User-visible per-arm
# output is a separate criterion, even for groups that cover the component behavior.
SCOPE = {
    2: "HTTP schema/versions and typed metadata receipts. Cross-tenant noninterference across all paths has no complete observation for this key.",
    3: "Original/replacement mapping and revocation are exercised. Ambiguous identity and overlapping intervals are not both adjudicated by this task's checks.",
    4: "Overlap, conflict and a versioned correction are observed. No per-arm current-vs-stale external response is joined to them.",
    5: "Gap diagnostics, blocking, cycles, absence of sends and reopening exercised by the deterministic gate.",
    6: "Typed conditional output, assumptions, restricted operations and denied causal statements exercised on the reference gate.",
    7: "Retry deduplication, budget ceiling and checkpoint recovery exercised in separate worker processes.",
    8: "Required-atom and changed-revision assertions, withdrawal and token class exercised on the isolated component.",
    10: "Two compiled SQL outputs. No per-key build/impact chain, refused publication and independently checked valid publication in this archive.",
    11: "Knowledge/tenant controls exercise normal denials. Original specialist negative-case coverage over all applicable routes is missing.",
    12: "Four exact proposal/observation checks. No complete per-key changed, expired and denied execution cases.",
    13: "One retry and durable native result across a worker restart. Cancel, resume and compensation are not all covered.",
    14: "Capability intersection and limited visibility exercised with a physical receiver. Scope is the isolated reference adapter/host.",
    15: "Lifecycle, session withdrawals and scoped records exercised on the reference knowledge service.",
    16: "Scope, immediate revocation and delete propagation exercised on the reference knowledge/storage instance.",
    17: "Archived trace files, gated action and replay evidence exercised in the trace component; the customer response is separate.",
    18: "Score eligibility, incomplete/unknown status handling and replay controls exercised on the ledger component."
}


def verify():
    original = ROOT/"evidence/revised-generic/20261130/f4"
    idx = original/"registered-keys.jsonl.gz"
    cases = {r["id"]:r for r in read(ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json")["tasks"]}
    product = read(original/"trial-design.json")
    seen, rows, tasks, cache = set(), [], {}, {}
    for raw in gzip.decompress(idx.read_bytes()).splitlines():
        record = json.loads(raw)
        control = record["added_native_control"]
        if not control:
            continue
        task, arm, seed = (record[k] for k in ("task","variant","seed"))
        key = (task,arm,seed)
        assert key not in seen
        seen.add(key)
        link = control["run"]
        number = int(task[-2:])
        if link["sha256"] not in cache:
            with ZipFile(checked(link)) as bundle:
                receipt = json.loads(bundle.read("receipt.json"))
                assert set(bundle.namelist()) == {"receipt.json",*receipt["raw"]}
                for filename, sha in receipt["raw"].items():
                    assert digest(bundle.read(filename)) == sha
                inspected = json.loads(bundle.read("checks.json"))
            assert ref(ROOT/receipt["script"])["sha256"] == receipt["script_sha256"]
            assert datetime.fromisoformat(receipt["started"]) <= datetime.fromisoformat(receipt["finished"])
            cache[link["sha256"]] = (receipt,inspected)
        receipt,inspected = cache[link["sha256"]]
        assert (receipt["arm"],receipt["seed"]) == (arm,seed)
        if control["group"] in ("score","handoff"):
            relevant = inspected
        else:
            relevant = [v for v in inspected if v["case"].startswith(f"T-AC{number:02}-")]
        assert len(relevant) == receipt["checks"][task] == control["checks"]
        matched = sum(v.get("actual",v.get("observed")) == v["expected"] for v in relevant)
        assert matched == len(relevant) and all(v["passed"] is True for v in relevant)
        assert record["original_advisory_responses"] and record["full_end_to_end_verdict"] is None
        item = tasks.setdefault(task, dict(registered=0,matched_component_assertions=0,expected=cases[task]["expected"],
              native_scope=SCOPE[number],control=control["group"],complete_business_scores=0))
        item["registered"] += 1
        item["matched_component_assertions"] += matched
        rows.append(dict(task=task,variant=arm,seed=seed,status="PARTIAL",matched=matched,observation=link,
                         business_score=None))
    assert len(cache) == 336 and len(rows) == 672 and set(SCOPE) == {int(k[-2:]) for k in tasks}
    assert all(r["registered"]==42 for r in tasks.values())
    return save("ac-control-coverage",dict(original_index=ref(idx),original_protocol=ref(original/"trial-design.json"),
        original_candidate=product["candidate"],expected_source=ref(ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json"),
        procedure=ref(ROOT/"tests/reference_revision/f4/matrix.py"),recalculator=ref(Path(__file__).resolve()),
        directly_recomputed=sum(v["matched_component_assertions"] for v in tasks.values()),zip_count=len(cache),keys=len(rows),
        complete_business_scores=0,common_unresolved="None of these controls takes the actual advisory response as its input or proves that the registered arm's final business output satisfied the compound expected result. The original trial bound the component and advisory runs by the key and reported them separately.",
        tasks=tasks,rows=rows))


if __name__ == "__main__":
    print(verify())
