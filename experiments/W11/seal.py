"""Index only the measured per-view operations and retain the untested parts of each card."""
import hashlib
import json
from pathlib import Path
import sys

from views import OPERATIONS

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
UNTESTED={
    "U01":"Reconnect/event-sequence continuity and task completion by downstream modules.",
    "U02":"Dedicated source probe/suspension, source watermarks and deletion feed from a real source.",
    "U03":"Domain-level semantic mapping, diff view and independent source retrieval.",
    "U04":"Complete role-dependent context, actual model usage and source deletion/replacement.",
    "U05":"Actual validation execution and CI artifacts after admission; version-bound impact display.",
    "U06":"Full production approval lifecycle, delegated identities, and human expiry notifications.",
    "U07":"Real receipt reconciliation, verified business effects, cancellation and compensating execution.",
    "U08":"Integrating the separately tested signed knowledge guard with real publication endpoints.",
    "U09":"Real cost/health/trace inventory, tenant configuration changes and backup/restore workflows.",
}
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(inputs,evidence):
    graph=json.loads((inputs/"plan/dispatch/dag.json").read_bytes())
    criteria=json.loads((inputs/"plan/gates/poc_exit.json").read_bytes())["assertions"]
    for suffix in ("T02",*sorted(OPERATIONS)):
        node="X-SCOPE-W11-"+suffix
        spec=next(row["detail"] for row in graph["nodes"] if row["id"]==node)
        base=evidence/node
        if suffix=="T02":
            files=[HERE/"host_modes.py",HERE/"mode_receiver.py",base/"attempt-003/received.sqlite",*(base/"attempt-003").glob("*.jsonl")]
            cells=[json.loads(s) for s in (base/"attempt-003/cells.jsonl").read_bytes().splitlines()]
            assert len(cells)==12 and all(all(c["checks"].values()) for c in cells)
            tested="4 integration shapes × 3 control modes with local model proposals, gated synthetic delivery, constrained peer handoff and disconnected generation reauthorization."
            limits="C2 only on individually routed operations. No full egress inventory, recorded provider token usage or C3 claim."
            passed=sum(len(c["checks"]) for c in cells)
        else:
            files=[HERE/f for f in ("views.py","view.html","view_probe.py","domain_probe.py")]+[
                base/"attempt-003/observations.jsonl",base/"attempt-003/manifest.json",base/"domain-001/observations.jsonl"]
            raw=[json.loads(line) for f in files if f.name=="observations.jsonl" for line in f.read_bytes().splitlines()]
            assert all(v["passed"] for v in raw)
            tested=dict(three_ports=OPERATIONS[suffix],guarantees="six browser states plus observed per-operation P01 database/outbox receipts, tenant filtering and denial")
            limits=UNTESTED[suffix]+" The read projection and credential issuer are synthetic. Pagination tested on one row, Chinese locale and one time zone."
            passed=len(raw)
        pins={str(p.resolve().relative_to(ROOT).as_posix()):digest(p) for p in files}
        source={p:digest(inputs/p) for p in spec["inputs"]}
        source["plan/dispatch/dag.json"]=digest(inputs/"plan/dispatch/dag.json")
        packet=dict(node_id=node,producer_id="Codex /root/platform",scope="F0 / local synthetic operation subset",tested=tested,
                    checks_passed=passed,remaining=limits,pins=pins,frozen_inputs=source,
                    poc={p:[{"id":c["id"],"criterion":c["criterion"],"full_scope_pass":False} for c in criteria if c["id"].startswith(p+".")]
                         for p in spec["poc"]},
                    rollback="Remove isolated fixture and discard temporary source DB. No deployment or external effect.",
                    alternative="Compared HTTP, process-independent CLI and browser projections against the source" if suffix!="T02"
                                else "Compared embedded invocation, loopback HTTP, private pipe and a two-stage orchestration on identical proposals",
                    costs="Locally installed software, no paid or remote service. Site licensing, usage, cost and qualification remain unmeasured.",
                    formal_acceptance=False)
        target=base/"attempt-003/subject.json"
        with target.open("x",encoding="utf8") as f:json.dump(packet,f,ensure_ascii=False,indent=2)
        print(node,digest(target),passed)


if __name__=="__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
