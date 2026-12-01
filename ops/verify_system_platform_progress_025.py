"""Bind the independently replayed isolated CI and ordinary source-write subsets to their DAG nodes."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, checked, classify, read, ref, save
from verify_system_report_ci_025 import verify as verify_ci
from verify_system_workorder_permissions_025 import verify as verify_permissions


def verify(node):
    if node == "W08-T03":
        proof = verify_ci()
        text = "Six isolated Git receiver branches verified all 66 published workbook blobs, including the 30 distinct source watermarks, 30 rollbacks and zero ref changes on the unregistered version. The declared hosted Fabric/OneLake, CI provider and SSRS pipeline remain unresolved."
    elif node == "CHECK-P02":
        proof = verify_permissions()
        result = read(checked(proof))
        text = ("Independent readback of 300 source write attempts found 200 approved transfers and zero changes in all "
                "100 requests during owner withdrawal. Per-phase P95 milliseconds: "+str(result["p95_ms"])+
                ". Denial reason captured at the caller. The complete multi-channel source audit and specialist evidence remain outstanding.")
    else:
        raise ValueError(node)
    report = read(checked(proof))
    reg, end = report["registration"], report["execution"]
    plan, run = read(checked(reg)), read(checked(end))
    graph = {n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes = {}
    classify(nodes,graph,node,"PARTIAL",text,proof)
    raw = [proof,reg,end] + (plan["prior_native"]+[run["bundle"]] if node=="W08-T03" else [run["receiver"],run["authority"]])
    return save("platform-progress-025-"+node,dict(revision="CR-F2-005",
        candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=plan["candidate"],dataset=reg,runner=plan["runner"],raw=raw,
                         registered_at=plan["registered_at"],started_at=run["started_at"],ended_at=run["ended_at"],
                         window_sources=[reg,end],data_origin="SYNTHETIC",isolation="Local isolated source or receive process with synthetic records.")))


if __name__=="__main__":
    print(verify(sys.argv[1]))
