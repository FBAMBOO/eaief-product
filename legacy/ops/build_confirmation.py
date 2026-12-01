"""Build a self-contained, offline human response form from the handoff evidence."""
import argparse
from collections import Counter
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile

OPS = Path(__file__).resolve().parent
ROOT = OPS.parent
sys.path.insert(0, str(OPS))
from build_confirmation_data import build_data, SCOPE_BATCH
from dispatch import read_response_intakes, sha
from incremental_decisions import DISPATCH, load_catalog, read_reference
from f4_preparation import build_f4_catalog
from f4_repairs import pending_batch


def intake_for_form(data, item_ids):
    if not (ROOT / "evidence/admission/returns").exists():
        return None
    with (ROOT / "evidence/dispatch/tasks.tsv").open(encoding="utf-8-sig", newline="") as ledger:
        nodes = {row["node"] for row in csv.DictReader(ledger, delimiter="\t")}
    latest, summary = read_response_intakes(ROOT, data["dagSha256"], nodes, packet_sha256=data["packetSha256"])
    if not latest:
        return None
    items = {}
    for key, observation in latest.items():
        if key not in item_ids or not all(isinstance(observation.get(k), str) and observation[k].strip()
                                          for k in ("label", "detail")):
            raise ValueError(f"The matter or description of the outcome of the receipt does not correspond to the current confirmation form {key}")
        items[key] = {k: observation[k] for k in ("disposition", "label", "detail", "nodes")}
        items[key]["exportedAt"] = observation["exported_at"]
    newest = max(summary["receipts"], key=lambda r: (
        datetime.fromisoformat(r["exported_at"].replace("Z", "+00:00")), r["response_sha256"]))
    raw = (ROOT / newest["receipt"]).read_bytes()
    if sha(raw) != newest["receipt_sha256"]:
        raise ValueError("Incoming results change during reading, please recreate confirmation form")
    recent = json.loads(raw)
    counts = Counter(row["label"] for row in recent["items"])
    return dict(count=summary["receipt_count"], latestExportedAt=newest["exported_at"], items=items,
                latestCounts=[dict(label=label, count=count) for label, count in counts.items()])


def registered_scopes(catalog, items=()):
    if not catalog:
        return []
    folder = ROOT / DISPATCH
    pointer = json.loads((folder / "current.json").read_bytes())
    if pointer["scope_candidates"] != catalog["candidate_packet"]:
        raise ValueError("Development of records updated during construction, please recreate")
    registry = read_reference(folder, pointer["registry"], r"progress-[a-f0-9]{64}\.json")
    measurement = registry["records"].get("W06-T03", {})
    if measurement.get("status") in {"REWORK", "INCONCLUSIVE"}:
        for entry in items:
            if entry["id"] == "Q06":
                entry["context"].append(dict(label="Context Projection Actual Test W06-T03", text=measurement["reason"]))
                handoff_path = ROOT / "evidence/W06-T03/q06-handoff.json"
                if handoff_path.is_file():
                    handoff = json.loads(handoff_path.read_bytes())
                    if handoff["candidate_sha256"] == measurement["subject_sha256"]:
                        entry["context"].extend(dict(label="Pending provision or signature", text=material) for material in handoff["open_materials"])
    for check_id, form_items in (("CHECK-P04", {"Q06", "W12-T02"}),
                                 ("CHECK-P01", {"ENTRY-I-IDENTITY", "Q02", "Q07", "Q11"})):
        assessment = registry["records"].get(check_id)
        if not assessment or assessment["status"] != "INCONCLUSIVE":
            continue
        subject = read_reference(folder, assessment["evidence"]["subject"], r"additional-work/[a-f0-9]{64}/subject")
        for entry in items:
            if entry["id"] in form_items:
                entry["context"].append(dict(label=check_id.removeprefix("CHECK-") + "Local review completed",
                                             text=assessment["reason"]))
                entry["context"].extend(dict(label=row["id"] + "To be completed", text=row["limits"]) for row in
                                        subject["items"] if row["status"] == "INCONCLUSIVE")
    records = []
    for node, record in sorted(registry["records"].items()):
        if not node.startswith("S-SCOPE-") or record["status"] != "ACCEPTED":
            continue
        ref = record["evidence"]["authority"]
        # F4 test grants are rendered from the separately verified F4 catalog.
        if node.startswith("S-SCOPE-W12-") and ref["path"].startswith("permit-registrations/"):
            continue
        signed = read_reference(folder, ref, r"owner-registrations/[a-f0-9]{64}/S-SCOPE-W\d{2}-[A-Z]\d{2}-authority\.json")
        if signed["node_id"] != node or signed["subject_sha256"] != record["subject_sha256"]:
            raise ValueError("Approval does not match candidatures" + node)
        obj, = signed["object_manifest"]
        records.append(dict(node=node, operation=obj["adoption_operation"], tested=obj["tested"],
                            limitations=obj["limitations"], subject=record["subject_sha256"], receipt=ref["sha256"]))
    return records


def ingestion_note(catalog):
    if not catalog:
        return {}
    for row in catalog["items"]:
        if (row["node_id"] != "S-SCOPE-W04-T02"
                or row["subject_sha256"] != "414e8c66f67d8b77bbcb53bafd1a0c4ef394efa7d0cf6a8d3d631442b505fe1f"):
            continue
        path = Path(row["subject_path"]).with_name("coverage.json")
        raw = (ROOT / path).read_bytes()
        if sha(raw) != "ebc4753fdb748b9eea97706a62fc14e1dcce6ff5a54e50f979e16584e679a1d5":
            raise ValueError("The inspection coverage list for the ingestion contract does not match the data.")
        coverage = json.loads(raw)
        review_raw = (ROOT / row["review_path"]).read_bytes()
        if sha(review_raw) != row["review_sha256"]:
            raise ValueError("The original independent review of the ingestion contract did not match")
        checks = json.loads(review_raw)["checks"]
        cases = coverage["local_cases"]
        observations = (ROOT / path.with_name("observations.jsonl")).read_bytes()
        if (sha(observations) != coverage["observations_sha256"]
                or [json.loads(line)["case"] for line in observations.splitlines()] != cases):
            raise ValueError("Ingestion contract observation does not match coverage list")
        return {row["node_id"]: dict(
            observations=f"Local File,SQLite Read-only queries and loops HTTP API Complete {len(cases)} Observation, covering cursor advancement, repetition or late event, commission withdrawal, interruption and recovery."
                         f"Independent review rerun {checks['fresh_replay_count']} Item, separate check {len(checks['heldout_native_source_transitions'])} Subsource status change.",
            limits=f"Real business files,SQL or API and actual deletion of delivery still pending {coverage['downstream_qualification']} Verification.",
            source=path.as_posix(), sha256=sha(raw))}
    return {}


def render():
    data = build_data(ROOT)
    items = [item for group in data["groups"] for item in group["items"]]
    item_ids = {item["id"] for item in items}
    if len(item_ids) != len(items):
        raise ValueError("Confirm Object Number Repeated")
    for item in items:
        keys = [field["key"] for field in item["fields"]]
        if len(set(keys)) != len(keys) or "decision" in keys:
            raise ValueError(f"{item['id']} Field name containing duplicates or reservations")
    data["intake"] = intake_for_form(data, item_ids)
    request_bytes = (ROOT / "evidence/admission/requests.json").read_bytes()
    if sha(request_bytes) != data["packetSha256"]:
        raise ValueError("Confirm that the package has changed during construction, regenerated")
    titles = {item["id"]: item["title"] for item in items}
    candidates = []
    for proposal in json.loads(request_bytes)["research"]:
        adr = proposal["node"].removeprefix("X-")
        node = "S-" + adr
        candidates.append(dict(node_id=node, scope_id=proposal["scope_id"], title=titles[node],
                               batch=SCOPE_BATCH[adr], operation=proposal["operation"],
                               subject_sha256=proposal["subject"]["sha256"], exclusions=proposal["exclusions"]))
    data["ownerCandidates"] = candidates
    source = ROOT / "evidence/admission/project-development/owner-decisions.json"
    registered = {}
    if source.exists():
        from owner_decisions import validate_owner_decisions
        decisions = validate_owner_decisions(source, root=ROOT)
        registered = {row["node_id"]: row["decision"] for row in decisions["decisions"]}
    data["ownerRegistered"] = registered
    data["incremental"] = load_catalog(ROOT) if (ROOT / DISPATCH / "current.json").exists() else None
    data["registeredScopes"] = registered_scopes(data["incremental"], items)
    data["incrementalNotes"] = ingestion_note(data["incremental"])
    data["f4Preparation"] = build_f4_catalog(ROOT, data["dagSha256"]) if data["incremental"] else None

    from material_followup import project as project_material_returns
    data["materialReturns"] = project_material_returns(ROOT,data["f4Preparation"],items) if data["f4Preparation"] else {}
    data["f4Repairs"] = pending_batch()
    from acceptance_owner import offers as ac_offers, registered as ac_registered
    data["acOwnerOffers"]=ac_offers() if data["incremental"] else []
    data["acOwnerRegistered"]=ac_registered() if data["incremental"] else []
    sit = ROOT / "evidence/admission/sit-preparation"
    if sit.is_dir():
        from check_confirmation import validate as check_answers
        from f4_materials import validate as check_materials
        answers = sit / "site-and-gate-materials.json"
        checked = check_answers(answers)
        raw = answers.read_bytes()
        if sha(raw) != checked["response_sha256"] or any(r["kind"] != "notes_only" for r in checked["answers"]):
            raise ValueError("SIT prefill draft material for current confirmation package only")
        f4 = (sit / "F4-test-preparation-materials.json").read_bytes()
        check_materials(f4, data["f4Preparation"])
        data["sitPreparation"] = dict(
            answers={r["item_id"]: r["fields"] for r in json.loads(raw)["answers"]},
            tests={r["node_id"]: r["material"] for r in json.loads(f4)["entries"]})
    elif data["materialReturns"].get("human") or data["materialReturns"].get("tests"):
        received=data["materialReturns"]
        data["sitPreparation"]=dict(answers={k:v["fields"] for k,v in received["human"].items()},
                                    tests={k:v["material"] for k,v in received["tests"].items()})

    ui = OPS / "confirmation_ui"
    page = (ui / "shell.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    payload = payload.translate(str.maketrans({
        "<": r"\u003c", ">": r"\u003e", "&": r"\u0026",
        "\u2028": r"\u2028", "\u2029": r"\u2029",
    }))
    inserts = {
        "FINAL_LINK": ('<a class="button button-alt" href="central-confirmation-workbench.html">Current round of focused recognition and replenishment</a>'
                       if (ROOT / "evidence/synthetic-acceptance/20261130/ac-matrix-003.json").is_file() else ""),
        "STYLE": "<style>" + (ui / "style.css").read_text(encoding="utf-8") + "</style>",
        "DATA": '<script type="application/json" id="eaief-data">' + payload + "</script>",
        "STATE": "<script>" + (ui / "state.js").read_text(encoding="utf-8") + "</script>",
        "UI": "<script>" + (ui / "ui.js").read_text(encoding="utf-8") + "</script>",
        "DECISION_BUNDLE": "<script>" + (ui / "decision_bundle.js").read_text(encoding="utf-8") + "</script>",
        "AC_OWNER": "<script>" + (ui / "ac_owner.js").read_text(encoding="utf-8") + "</script>",
        "OWNER": "<script>" + (ui / "owner.js").read_text(encoding="utf-8") + "</script>",
        "TEST_PERMITS": "<script>" + (ui / "f4.js").read_text(encoding="utf-8") + "</script>",
    }
    for name, content in inserts.items():
        marker = f"<!--{name}-->"
        if page.count(marker) != 1:
            raise ValueError(f"Template missing unique placeholder {name}")
        page = page.replace(marker, content)
    return page


def write_page(output, page):
    body = page.encode("utf-8")
    if not output.exists() or output.read_bytes() != body:
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
            stream.write(body)
            staged = Path(stream.name)
        try:
            os.replace(staged, output)
        finally:
            staged.unlink(missing_ok=True)


if __name__ == "__main__":
    primary = ROOT / "evidence/admission/confirmation-workbench.html"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=primary)
    args = parser.parse_args()
    from reference_dispatch import active
    import reference_workbench
    is_revised = active()
    page = reference_workbench.render() if is_revised else render()
    if args.output.resolve() == primary and (ROOT / "evidence/synthetic-acceptance/20261130/ac-matrix-003.json").is_file():
        import build_final_confirmation
        write_page(build_final_confirmation.OUTPUT, page if is_revised else build_final_confirmation.render())
    write_page(args.output, page)
    sys.stdout.reconfigure(encoding="utf-8")
    print(args.output)
