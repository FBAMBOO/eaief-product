"""Capture the scoped admission frontier against an immutable scheduler ledger."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))

from assess_reference_admission import BASE, OUT, REV, content, read, ref, write


def checked(link):
    return json.loads(content(link))


def accepted_owner_result(row):
    if row["state"] == "ACCEPTED" and row.get("subject"):
        subject = checked(row["subject"])
        if "decision_source" in subject and "owner_words" in subject:
            return {k: subject[k] for k in ("decision_source", "owner_words", "scope", "candidate")}


def pending_material_groups(ledger):
    groups = {}
    for node in ledger.get("awaiting_materials", []):
        decision = ledger["nodes"][node]["owner_decision"]
        link = decision["assessment"]
        pin = link["sha256"]
        if pin not in groups:
            assessment = checked(link)
            group = {"assessment": link, "response": decision["response"], "nodes": {},
                     "shared_followup": assessment["shared_followup"], "observations": assessment["observations"]}
            groups[pin] = (assessment, group)
        assessment, group = groups[pin]
        finding = assessment["nodes"][node]
        group["nodes"][node] = {k: finding[k] for k in (
            "owner_decision", "requested_candidate", "application_window", "as_of_export", "qualification")}
    return [group for _, group in groups.values()]


def scoped_grants(state):
    grants = state.get("grants", {})
    if not grants and state.get("receipt") and state.get("subject"):
        grants = {state["receipt"]: state}
    result = {}
    for receipt, value in grants.items():
        subject = checked(value["subject"])
        grant = subject.get("grant")
        if not grant:
            continue
        result[receipt] = {
            "subject": value["subject"],
            "review": value["review"],
            "candidate": grant["candidate"],
            "oracle": grant["oracle"],
            "account": grant["account"],
            "operation": grant["operation"],
            "limits": grant["limits"],
            "window": [grant["from"], grant["until"]],
            "environment": grant["environment"],
            "tenant": grant["tenant"],
        }
    return result


def frontier():
    source = OUT / "reference-admission.json"
    ledger_link = read(REV / "dispatch/current.json")["ledger"]
    ledger = checked(ledger_link)
    proposals = read(source)["rows"]
    dag = {n["id"]: n for n in read(BASE / "dispatch/dag.json")["nodes"]}
    rows = {}
    for node, state in ledger["nodes"].items():
        old = proposals.get(node, {})
        criterion = dag[node]
        row = {"state": state["state"], "kind": criterion["kind"], "level": criterion["level"],
               "role": criterion["role"], "predecessors": criterion["deps"],
               "waiting_on": state["waiting_on"]}
        if old:
            row["initial_assessment_ref"] = "rows/" + node
            for name in ["target_G", "target_I", "target_card"]:
                if name in old:
                    row[name] = old[name]
        for name in ["receipt", "historical_receipt", "historical_assessment",
                     "historical_qualification_observation", "review", "subject", "application",
                     "remaining_predicates", "unresolved_candidate_nodes", "assessed_scopes", "owner_decision",
                     "completed_run_ledger"]:
            if name in state:
                row[name] = state[name]
        if node in ("F3", "SIGN-AC10"):
            adoption = accepted_owner_result(state)
            if adoption:
                row["accepted_owner_result"] = adoption
        if criterion["kind"] == "signature" and state.get("subject"):
            row["enrolled_scope"] = scoped_grants(state)
        if state.get("assessed_scopes"):
            row["assessed_scopes"] = {}
            for receipt, assessed in state["assessed_scopes"].items():
                subject = checked(assessed["subject"])
                checked(assessed["review"])
                scope = {name: assessed[name] for name in ("state", "subject", "review")}
                for name in ("scope", "candidate", "dataset_manifest", "execution_permit"):
                    if name in subject:
                        scope[name] = subject[name]
                row["assessed_scopes"][receipt] = scope
        if row["waiting_on"]:
            row["direct_blockers"] = {k: ledger["nodes"][k]["state"] for k in row["waiting_on"]}
        if state["state"] in ("READY", "INCONCLUSIVE", "SCOPED_DECISION_REQUIRED", "WAIT_AUTHORITY"):
            candidates = []
            for path in sorted((REV / "admission").rglob(node + ".json")):
                if path.parent.name == "subjects":
                    continue
                link = ref(path)
                if link == state.get("subject"):
                    continue
                obj = read(path)
                if obj.get("node") == node and obj.get("candidate") and (obj.get("execution_permit") or obj.get("grant")):
                    candidates.append(link)
            if candidates:
                row["other_materials_for_scope_review"] = candidates
        rows[node] = row
    notes = {}
    for node, files in {
        "ENTRY-I-EVALUATION": ["admission/Q06-CR004-BLIND-001/commitment.json", "admission/q06-readback.json"],
        "W06-T03": ["admission/W06-T03.json", "admission/q06-readback.json"],
        "S-SCOPE-W11-T03": ["admission/w11-model-host-004/model-asset-authority.json"],
        "S-SCOPE-W12-T04": ["admission/matrix-technical-gold-001/gold.json", "admission/matrix-technical-gold-001/native-replay.json"],
        "S-SCOPE-W12-F21": ["admission/matrix-technical-gold-001/gold.json", "admission/matrix-technical-gold-001/native-replay.json"],
        "S-SCOPE-W12-F22": ["admission/matrix-technical-gold-001/gold.json", "admission/matrix-technical-gold-001/native-replay.json"],
    }.items():
        assert node in rows
        notes[node] = [ref(REV / p) for p in files]
    result = dict(schema="EAIEF.REFERENCE.SCOPE.FRONTIER.v1", baseline=ledger["baseline"],
                  ledger=ledger_link, initial_assessment=ref(source), graph=ref(BASE / "dispatch/dag.json"),
                  source_scope_evidence=notes, counts=dict(Counter(r["state"] for r in rows.values())),
                  ready=ledger["ready"], decisions=ledger["decisions"],
                  awaiting_materials=ledger.get("awaiting_materials", []), material_groups=pending_material_groups(ledger),
                  nodes=rows, generated_at=datetime.now(timezone.utc).isoformat(),
                  interpretation="Each licence applies only to its original account, tenant, operation, object, ceiling and window.")
    name = OUT / "frontiers" / (ledger_link["sha256"] + ".json")
    if name.exists():
        frozen = read(name)
        result["generated_at"] = frozen["generated_at"]
        # A new candidate may have arrived while the ledger was unchanged.
        if frozen != result:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            name = name.with_name(ledger_link["sha256"] + "-" + stamp + ".json")
    assert len(result["nodes"]) == len(dag)
    print(json.dumps(write(name, result), ensure_ascii=False))


if __name__ == "__main__":
    frontier()
