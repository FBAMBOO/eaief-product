"""Render the offline collection sheet alongside the project confirmation workbench."""
import json
from hashlib import sha256
from pathlib import Path
import re

from acceptance_owner import DEST, offers, registered
from check_confirmation import MAX_BYTES, MAX_TEXT
from f4_materials import SECRET
from final_confirmation_data import build
from incremental_decisions import read_reference, require

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ops/confirmation_ui"
OUTPUT = ROOT / "evidence/admission/central-confirmation-workbench.html"


def followup_evidence(subject, direction):
    ledger = json.loads((ROOT / "evidence/isolated-development/20261130/ledger.json").read_bytes())
    refs = ledger["evidence_groups"].get("owner_followup", [])
    matches = [ref for ref in refs if ref["path"].endswith("/owner-direction-001/index.json")]
    if not matches:
        return None
    index_ref, = matches

    def checked(ref):
        path = (ROOT / ref["path"]).resolve()
        require(path.is_relative_to(ROOT / "evidence"), "Individually, the evidence goes beyond the evidence catalogue in this case.")
        raw = path.read_bytes()
        require(sha256(raw).hexdigest() == ref["sha256"], "Item-by-case evidence difference" + ref["path"])
        return raw

    index = json.loads(checked(index_ref))
    records = json.loads(checked(index["registry"]))
    enrolled = records["records"]["SIGN-AC12"]
    require(enrolled["status"] == "ACCEPTED" and records["binding"] == direction["target"]
            and read_reference(DEST, enrolled["evidence"]["subject"], r"additional-work/[a-f0-9]{64}/subject") == subject,
            "The itemized evidence index is different from the AC-12 entries")
    review = read_reference(DEST, enrolled["evidence"]["review"], r"additional-work/[a-f0-9]{64}/review\.json")
    require(index["independent_scope_review"] == {"path": review["original_review"], "sha256": review["original_review_sha256"]}
            and index["owner_direction"] == subject["scope_direction"] and index["owner_message"] == subject["chat_source"]
            and index["formal_stage_acceptances"] == index["site_release_authorizations"] == 0,
            "Indexed evidence items not bound to current isolated decision and independent verification")
    checked(index["independent_scope_review"])
    registered = [(r["id"], r["disposition"]) for r in direction["items"]]
    require([(r["id"], r["owner_direction"]) for r in index["items"]] == registered, "Different subjects on a case-by-case basis")
    materials = {ref["path"]: ref for r in index["items"] for ref in r["materials"]}
    for ref in materials.values():
        checked(ref)
    results = {}
    for row in index["items"]:
        require(row["formal_stage_decision"] is None and row["local_result"] and row["materials"]
                and all(materials[ref["path"]] == ref for ref in row["materials"]), "Wrong line-by-line coverage or binding")
        results[row["id"]] = {k: row[k] for k in ("local_result", "remaining", "materials")}
    return {"index": index_ref["path"], "items": results}


def registered_direction(filed):
    if not filed:
        return None
    pointer = json.loads((DEST / "current.json").read_bytes())
    registry = read_reference(DEST, pointer["registry"], r"progress-[a-f0-9]{64}\.json")
    row = registry["records"]["SIGN-AC12"]
    subject = read_reference(DEST, row["evidence"]["subject"], r"additional-work/[a-f0-9]{64}/subject")
    require(row["status"] == "ACCEPTED" and row["binding"] == registry["binding"]
            and row["subject_sha256"] == row["evidence"]["subject"]["sha256"]
            and subject["node_id"] == "SIGN-AC12" and subject["target_sha256"] == filed["target_sha256"]
            and subject["submitted"] == {"path": filed["response"], "sha256": filed["response_sha256"]},
            "Current AC-12 Record Object Different from Reply")
    if "scope_direction" not in subject and "chat_source" not in subject:
        return None
    require("scope_direction" in subject and "chat_source" in subject, "Lack of scope or original text for the current round of executive decisions")
    folder = Path(filed["response"]).parent
    require(re.fullmatch(r"evidence/admission/project-development/returns/[0-9]{8}T[0-9]{6}Z", folder.as_posix()),
            "Invalid archive directory of the current decision")

    def original(ref, name):
        path = folder / name
        require(ref["path"] == path.as_posix(), "Different archive files for this round")
        raw = (ROOT / path).read_bytes()
        require(sha256(raw).hexdigest() == ref["sha256"], "Original decision of current round different" + name)
        return raw

    chat = original(subject["chat_source"], "owner-message.txt").decode("utf8")
    direction = json.loads(original(subject["scope_direction"], "scope-decision.json"))
    provenance = json.loads(original(subject["provenance"], "provenance.json"))
    require(chat.strip() and direction["source"] == subject["chat_source"] == provenance["chat_source"]
            and direction["target"] == provenance["binding"] == registry["binding"]
            and provenance["scope_direction"] == subject["scope_direction"]
            and direction["workbench_snapshot"] == provenance["workbench"], "The range or the original conversation is different from the record, the receipt.")
    shown = original(direction["workbench_snapshot"], "workbench-as-shown.html").decode("utf8")
    payload, = re.findall(r'<script id="final-model" type="application/json">(.*?)</script>', shown, re.DOTALL)
    snapshot = json.loads(payload)
    model = snapshot["model"]
    items = direction["items"]
    material_ids = [item["id"] for group in ("groups", "cases", "gates") for item in model[group]]
    require(direction["schema"] == "eaief-isolated-workbench-direction-v1"
            and direction["catalog_sha256"] == model["catalog_sha256"]
            and snapshot["offer"]["target_sha256"] == subject["target_sha256"]
            and items[0] == {"id": "SIGN-AC12", "disposition": "APPROVE_SCOPED_ISOLATED_RESULT",
                             "subject_sha256": subject["target_sha256"]}
            and [r["id"] for r in items[1:]] == material_ids and len(set(material_ids)) == len(material_ids)
            and all(r["disposition"] == "PROCEED_WITH_ISOLATED_WORK" for r in items[1:])
            and direction["environment"] == "Synthetic data and in-situ isolation" and direction["field_access_granted"] is False
            and direction["formal_stage_signatures_issued"] == [], "isolated object, scope or on-site effect")
    return {"material_ids": material_ids, "received_at": direction["received_at"],
            "chat_source": subject["chat_source"]["path"], "record": subject["scope_direction"]["path"],
            "followup": followup_evidence(subject, direction)}


def render():
    model = build(ROOT)
    filed = next((row for row in registered() if row["node_id"] == "SIGN-AC12"), None)
    payload = {
        "model": model,
        "offer": next((row for row in offers() if row["node_id"] == "SIGN-AC12"), None),
        "filed": filed,
        "direction": registered_direction(filed),
        "limits": {"text": MAX_TEXT, "bytes": MAX_BYTES, "credential": SECRET.pattern},
    }
    packed = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    packed = packed.translate(str.maketrans({"<": r"\u003c", ">": r"\u003e", "&": r"\u0026"}))
    return ((UI / "final.html").read_text(encoding="utf8")
            .replace("<!--STYLE-->", "<style>" + (UI / "final.css").read_text(encoding="utf8") + "</style>")
            .replace("<!--SCRIPT-->", "<script>" + (UI / "final.js").read_text(encoding="utf8") + "</script>")
            .replace("<!--MODEL-->", '<script id="final-model" type="application/json">' + packed + "</script>"))
