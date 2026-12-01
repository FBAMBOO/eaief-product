"""Execute revision 005's isolated keyed analysis control on the registered product."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import query_archive_impact as trial
from reference_dispatch import RUN, ref, encoded, atomic, require

OUT = ROOT/"evidence/system-revision/005/evaluation/matrix"
F4 = ROOT/"evidence/revised-generic/20261130/f4"


def run():
    OUT.mkdir(parents=True,exist_ok=True)
    trial.TARGET=RUN/"reference-product-013/EAIEF-REF.zip"
    trial.PRIOR=RUN/"release-impact-013/registered-keys-013.jsonl.gz"
    trial.OUT=OUT/"actual-013"
    protocol=OUT/"protocol.json"
    expected=ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json"
    plan=dict(revision="CR-F2-005",candidate=ref(trial.TARGET),source_index=ref(trial.PRIOR),
              data_origin="synthetic",environment="isolated native child CLI and private local stores",
              standard=ref(expected),keyspace=ref(ROOT/".runtime/verified/F11/tests/benchmark_manifest.example.json"),
              frozen_inputs=ref(trial.SOURCE),collector=ref(Path(trial.__file__).resolve()),driver=ref(Path(__file__).resolve()),
              register_time=json.loads(protocol.read_bytes())["register_time"] if protocol.exists() else datetime.now(timezone.utc).isoformat(),
              population=1008,fresh_business_queries=126,query_tasks=sorted(trial.TASKS),
              scope="Execute exact registered analytics branch on release 013. Original arm/seed drafts retain their source generations. "
                    "Independently compare the keyed query, scope and evidence with the fixed dataset and per-task standard. "
                    "A missing composite business or gate predicate is not a pass. Keep component-only observations and unresolved keys explicit.",
              expectations={"baseline_rate":6,"current_rate":4,"relative_change":-1/3,"within":-1,"mix":-1,
                            "causal":False,"months":["2026-10","2026-11"],"cutoff":20,"required_source_witnesses":3},
              other_task_expectations={t["id"]:t["expected"] for t in json.loads(expected.read_bytes())["tasks"]},
              comparison="Report supports, misses and unknown by task/arm/seed on the same input. Never score an ablation better from a shared deterministic control.")
    if protocol.exists():
        require(protocol.read_bytes()==encoded(plan),"Different protocol")
    else:
        atomic(protocol,encoded(plan))
    if (trial.OUT/"impact.json").exists():
        print("Native keyed result already archived")
        return
    trial.run()
    atomic(OUT/"execution.json",encoded(dict(started=plan["register_time"],finished=datetime.now(timezone.utc).isoformat(),
          candidate=plan["candidate"],scope=ref(protocol),run=ref(trial.OUT/"impact.json"),bindings=ref(trial.OUT/"bindings.sqlite"),
          raw=ref(trial.OUT/"executions.sqlite"),fresh_queries=126)))


if __name__=="__main__":
    run()
