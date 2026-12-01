"""Bind the 030 ordinary report receiver evidence to its two open DAG nodes."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_observed import finish
from verify_system_reuse import checked, read
from verify_system_subscription_withdrawal_031 import verify as reconcile


def verify():
    proof = reconcile()
    score = read(checked(proof))
    reg, end = score["registration"], score["execution"]
    run = read(checked(end))
    findings = [
        ("CHECK-P02", "PARTIAL", "100 withdrawn subscription IDs generated zero new v2 deliveries. The receiver retained all 100 prior workbooks. Product-side denial logging and policy-only timing require separate evidence.", proof),
        ("W08-T03", "PARTIAL", "The local ReportViewer subscriber received the signed v2 workbook after regrant. Its durable receipts and bytes match the publisher. Hosted report publication and continuous delivery remain open.", proof),
    ]
    return finish("subscription-withdrawal-030", Path(__file__).resolve(), reg, end, findings,
                  reg, [proof, score["program"], *run["raw"]], run["started_at"], run["ended_at"],
                  [reg, end], "Sealed 030 isolated ordinary report API, source authority and two local receiver databases.")


if __name__ == "__main__":
    print(verify())
