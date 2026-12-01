"""Reconcile admitted work and remaining evidence with the frozen cards and project receipts."""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "ops"))
from f4_materials import catalog
from isolated_progress import artifact, read, technical_queue


def audit(out):
    base = ROOT / "evidence/admission/project-development/dispatch"
    pins = read(base / "current.json")
    sources = {}

    def verified(path, ref=None):
        raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        if ref and digest != ref["sha256"]:
            raise ValueError("Changed receipt " + str(path))
        sources[path.relative_to(ROOT).as_posix()] = digest
        return json.loads(raw)

    def bound(ref):
        return verified(base / ref["path"], ref)

    records = bound(pins["registry"])["records"]
    blockers = {r["node_id"]: r for r in bound(pins["blockers"])["nodes"]}
    dispatch = bound(pins["dispatch"])
    plan = ROOT / ".runtime/verified/plan"
    dag = {r["id"]: r for r in verified(plan / "dispatch/dag.json")["nodes"]}
    cards = verified(plan / "tasks/session_cards.json")
    if isinstance(cards, dict):
        cards = cards["tasks"] if "tasks" in cards else cards["cards"]
    statuses = {}
    blocked = {}
    for card in cards:
        key = card["id"]
        if key in blockers:
            row = blockers[key]
            blocked[key] = dict(dependencies=row["waiting_on"], frontier=row["unresolved_frontier"])
            assert set(row["waiting_on"]) <= set(dag[key]["deps"])
            assert row["unresolved_frontier"]
            statuses[key] = row["status"]
        else:
            statuses[key] = records[key]["status"]
    assert len(statuses) == 160

    criteria = {}
    for key in ["CHECK-P01", "CHECK-P04", "W06-T03", "W12-A10"]:
        row = records[key]
        subject = bound(row["evidence"]["subject"])
        bound(row["evidence"]["review"])
        criteria[key] = {"status": row["status"], "reason": row["reason"], "subject": row["evidence"]["subject"],
                         "review": row["evidence"]["review"],
                         "unmet_criteria": [{"id": x["id"], "criterion": x["criterion"], "limits": x["limits"]}
                                            for x in subject.get("items", []) if x.get("status") == "INCONCLUSIVE"]}

    requirements = verified(ROOT / "evidence/admission/requests.json")
    adr = {}
    for row in requirements["research"]:
        key = row["node"].replace("X-", "S-", 1)
        for name, pin in row["local_evidence"].items():
            assert artifact(ROOT / name)["sha256"] == pin
        adr[key] = {"registered": records[key]["status"], "local_scope": row["scope_id"],
                    "full_adr_requires": row["full_ADR_gap"], "questions": row["Q"]}
    assert len(adr) == 14
    missing_permits = {}
    eligible = []
    for row in catalog()["items"]:
        offer = row["permit_offer"]
        receipt = row.get("registered_permit")
        if receipt and (not offer["target"].get("integration_build") or offer["target_sha256"] == receipt["target_sha256"]):
            continue
        if offer["eligible"]:
            eligible.append(row["node_id"])
        else:
            missing_permits[row["node_id"]] = offer["conditions"]
    stages = ["F3-SLICE", "ENTRY-F3", "RUN-F3", "F3", "F4",
              *[k for k in dag if k.startswith(("CHECK-P", "ENTRY-I-", "QUAL-I-", "F5-D-"))]]
    stage_results = {key: {"status": blockers[key]["status"], "waiting_on": blockers[key]["waiting_on"]}
                     for key in stages if key in blockers}
    local = ROOT / "evidence/isolated-development/20261130"
    config = verified(local / "bindings.json")
    ledger = read(local / "ledger.json")
    queue = technical_queue(config, ledger["evidence_groups"])
    report = {"scope": "Independent read-only reconciliation of the internal synthetic project",
              "reviewed_at": datetime.now(timezone.utc).isoformat(), "reviewer": "Codex /root/gatework",
              "card_count": len(cards), "card_status_counts": dict(Counter(statuses.values())),
              "cards": statuses, "blocked_card_dependencies": blocked,
              "project_ready": dispatch["ready"], "ready_product_cards": dispatch["ready_product_cards"],
              "eligible_unfiled_f4_permits": eligible, "remaining_f4_permit_conditions": missing_permits,
              "local_group_status_counts": dict(Counter(g["state"] for g in queue.values())),
              "local_groups_needing_execution": {k: v for k, v in queue.items() if v["state"] != "OBSERVED"},
              "initial_g1_effective": verified(ROOT / "evidence/baselines/baseline-lock.json")["historical_G1_effective"]["effective_scope"],
              "adr": adr, "indeterminate": criteria, "stage_dependencies": stage_results,
              "source_sha256": sources, "stage_decisions": []}
    out.mkdir(parents=True, exist_ok=False)
    (out / "readback.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(len(cards), report["card_status_counts"], report["project_ready"], report["local_group_status_counts"])


if __name__ == "__main__":
    audit(Path(sys.argv[1]).resolve())
