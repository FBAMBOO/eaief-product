"""Bind each unresolved F4 dependency to its exact source criterion, completed subscopes, and remaining evidence."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent
AREA=BASE/"remediation-037/review"
SELF=Path(__file__).resolve()
NODES={
    "TRIAL-I-MODEL":(["fidelity","capability","subject","supply","named"],"Existing local models have separate identities with SDK."),
    "TRIAL-I-EVALUATION":(["rendering","capability","subject","causal","attribution","boundary","paired","position"],"Full programs and no search must reach the pre-recorded record in both tranches. The bottom line must also be completed with the same candidate complete variant matrix and missing business results."),
    "CHECK-P02":(["withdrawal","fidelity","mcp"],"All data sources of all specified channels are required for decision-making, denial of audit, issuance and site observation, and verification of all original conditions for the same candidate."),
    "W08-T03":(["delta","ci","named","sit","hosted_ci","fabric","local_ssrs"],"The name of the product still needs to be available for synthesis data Warehouse,OneLake and deployment SSRS service with the same watermark independent readback. Enterprise ADO and self-custody CI Archive Individually."),
    "W11-T03":(["mcp","named"],"Local protocols and four operations are covered. The host, account number, operation, tool and policy versions of each declaration must still be physically tested at the respective control borders."),
    "W12-B17":(["withdrawal","fidelity","specialist"],"Each of the 42 original keys also requires the fixing of specific original requests for business operations, verifiable business outputs and data source-end results."),
    "W12-A02":(["legacy"],"Recovering of the legal old version only has been verified. The remaining stand-alone findings, source audit and complete I/O list are still missing."),
    "W12-A11":(["withdrawal","fidelity","specialist"],"All data source, receiver, database and strategy audits of the original P-N examples must still be tied to the same candidate and original example.")}
FILES=dict(fidelity="review/prompt-fidelity-035-037.json",withdrawal="review/keyed-withdrawal-037.json",
           legacy="review/legacy-recovery-037.json",mcp="review/mcp-interop-037.json",delta="review/report-delta-037.json",
           ci="review/reference-ci-037.json",rendering="remediation-037/rendering/review/disposition.json",
           supply="remediation-037/model-capability/supply/receipt.json",
           paired="remediation-037/review/paired-budgets.json",position="remediation-037/node-work/choice-position/paired-panel-comparison.json",
           capability="remediation-037/model-capability/review/disposition.json",subject="remediation-037/model-capability/review/two-arm-qualification.json",
           attribution="remediation-037/model-capability/attribution/independent-review.json",causal="remediation-037/source-row-diagnosis/review.json",
           boundary="remediation-038/record-boundary/review.json",specialist="remediation-025/specialist-inventory/comparison.json",
           named="remediation-037/node-work/named-targets/isolated-registry.json",sit="remediation-037/node-work/named-targets/named-sit-and-isolation.json",
           hosted_ci="remediation-037/node-work/named-targets/hosted-ci-subject.json",fabric="remediation-037/node-work/named-targets/hosted-fabric-namespace.json",
           local_ssrs="remediation-037/node-work/named-targets/report-service-host.json")


def verify():
    capture=ref(AREA/"frontier-ledger.json")
    pinned=read(checked(capture))["ledger"];ledger=read(checked(pinned))
    dag=ref(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")
    graph={n["id"]:n for n in read(checked(dag))["nodes"]}
    assert set(ledger["measured_open"])==set(NODES)==set(ledger["f4_open_dependencies"])
    sources={k:ref(BASE/file) for k,file in FILES.items()}
    for pin in sources.values():checked(pin)
    assert read(checked(sources["specialist"]))["current_specialist_keys"]==0
    assert read(checked(sources["rendering"]))["outcome"]=="HOLD_DEVELOPMENT"
    records={}
    for k,(labels,remaining) in NODES.items():
        leaf=ledger["f4_open_dependencies"][k];path=leaf["path"]
        assert path[0]=="F4" and path[-1]==k
        assert all(b in graph[a]["deps"] and b in ledger["nodes"][a]["waiting_on"] for a,b in zip(path,path[1:]))
        records[k]=dict(state=leaf["state"],path=path,criterion=graph[k]["detail"].get("acceptance",graph[k]["detail"].get("threshold")),
                        original=graph[k]["reference"],ledger_review=leaf["review"],observed=[sources[x] for x in labels],remaining=remaining)
    return immutable(AREA/"open-node-inventory.json",dict(program=ref(SELF),frozen_ledger=pinned,capture=capture,graph=dag,
        formal_reference=ledger["reference_candidate"],stages={k:ledger["nodes"][k] for k in ("F3","F4","F5-D-LOCAL")},
        node_count=len(graph),dispatchable=ledger["ready"],nodes=records,
        scope="The eight primary technologies of this round F4 depend on them. Historical experiments, stand-alone models, official pending versions and site privileges and results are attributed to specific test subjects."))


if __name__=="__main__":
    if sys.argv[1:]==["capture"]:
        p=AREA/"frontier-ledger.json"
        if not p.exists():immutable(p,dict(ledger=read(BASE/"dispatch/current.json")["ledger"]))
    print(verify())
