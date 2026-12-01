"""Bind independently regraded 030 domain operations to their original runs and applicable DAG nodes."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, checked, classify, read, ref, save
from verify_system_disposition_quality_030 import verify as regrade


def verify():
    evidence=regrade()
    assessment=read(checked(evidence))
    reg, end=assessment["registration"],assessment["native_seal"]
    plan, sealed=read(checked(reg)),read(checked(end))
    assert plan["candidate"]==assessment["candidate"]==ref(OUT.parent/"release-030/candidate/EAIEF-REF.zip")
    assert sealed["registration"]==reg and plan["commitment"]==assessment["commitment"]
    records=[read(checked(item)) for item in sealed["rows"]]
    first=min(r["started"] for r in records)
    last=max(r["completed"] for r in records)
    assert plan["registered_at"]<=first<=last<=sealed["sealed_at"] and len(records)==36
    assert {r["id"] for r in records}=={r["id"] for r in assessment["observations"]}
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes={}
    for node,detail in (
        ("CHECK-P02","Reopened missing source, withdrawn source/task and partially signed release requests with their observed native calls and effects. Other required channels still need independent records."),
        ("W12-A02","Reconciled registered native metadata versions, page receipts, incompatible client versions and withdrawn authority on the sealed candidate. The full acceptance case has additional criteria."),
        ("W08-T03","Reopened three actual signed local report releases, receiver image bytes and idempotent retries. The hosted Fabric, OneLake and SSRS deployment scope is separate."),
        ("TRIAL-I-EVALUATION","Scored 24 original case conditions and 12 fresh blinded cases on the explicitly authorized native operation; generic model quality has a separate measured gate.")):
        classify(nodes,graph,node,"PARTIAL",detail,evidence)
    return save("native-operations-030",dict(revision="CR-F2-005",
        candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=plan["candidate"],dataset=[plan["public"],plan["commitment"]],runner=plan["runner"],
            raw=[evidence,assessment["program"],plan["source_driver"],*sealed["sources"].values(),*sealed["rows"]],
            registered_at=plan["registered_at"],started_at=first,ended_at=last,window_sources=[reg,end,*[p for p,r in zip(sealed["rows"],records) if r["started"]==first or r["completed"]==last]],
            data_origin="SYNTHETIC",isolation="Sealed installation, local product APIs and synthetic accounts; no model or hosted service was contacted by the native dispositions.")))


if __name__=="__main__":
    print(verify())
