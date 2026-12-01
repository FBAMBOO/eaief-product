"""Produce candidate-bound DAG findings from each separately observed subscriber policy run."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import finish
from verify_system_reuse import checked, read
from verify_system_subscriber_policy_031 import verify_one


def report(label, fixed):
    proof=verify_one(label,fixed)
    result=read(checked(proof))
    reg,end=result["registration"],result["execution"]
    run=read(checked(end))
    spec=read(checked(reg))
    p95=result["phases"]["v2-withdrawn"]["policy_including_audit_p95_ms"]
    finding=(f"Ordinary source-local report subscriptions had {result['native_denials']}/100 native refusal receipts. "
             f"Withdrawn subscriber policy P95 was {p95:.4f} ms. "
             "The full matrix of other report and egress routes remains open.")
    return finish(label+"-observed",Path(__file__).resolve(),reg,end,
                  [("CHECK-P02","PARTIAL",finding,proof)],reg,
                  [proof,result["program"],spec["delivery_driver"],spec["standard"],*run["raw"]],
                  run["started_at"],run["ended_at"],[reg,end],
                  "Candidate-specific ordinary subscription API, actual source owner and two isolated local receivers.")


def parent_030():
    return report("subscription-policy",False)


def component():
    return report("subscriber-audit-component",True)


if __name__=="__main__":
    print(parent_030())
    print(component())
