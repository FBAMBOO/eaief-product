"""Check project-owner responses to exact incremental development scopes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_confirmation import MAX_BYTES, ROOT, STAMP, check_calendar, check_shape, decode


DISPATCH = Path("evidence/admission/project-development/dispatch")
PACKET = Path("evidence/admission/requests.json")
SCHEMA = "eaief-owner-incremental-decisions-v1"
SUPPLEMENTS = Path("evidence/admission/project-development/independent-intake-audit")
ROW_KEYS = {"node_id", "scope_id", "operation", "target", "tested", "limitations", "subject_path",
            "subject_sha256", "x_receipt", "r_receipt", "review_path", "review_sha256", "status"}


def require(valid, reason):
    if not valid:
        raise ValueError(reason)


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return sha256(raw.encode("utf-8")).hexdigest()


def read_reference(folder, ref, pattern):
    check_shape(ref, {"path", "sha256"}, "Artiffact Index")
    require(isinstance(ref["path"], str) and re.fullmatch(pattern, ref["path"]), "Artifact path does not match dispatch snapshots")
    path = (folder / ref["path"]).resolve()
    require(path.is_relative_to(folder.resolve()), "Artifact outside the schedule directory")
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == ref["sha256"], "Schedule does not match" + ref["path"])
    return decode(raw)


def load_catalog(root=ROOT, candidate_ref=None):
    folder = root / DISPATCH
    pointer = decode((folder / "current.json").read_bytes())
    ref = candidate_ref if candidate_ref is not None else pointer["scope_candidates"]
    catalog = read_reference(folder, ref, r"progress-[a-f0-9]{64}-scope-candidates\.json")
    registry_ref = catalog["registry"]
    if candidate_ref is None:
        require(registry_ref == pointer["registry"], "Candidate list does not match the current ledger index")
    require(registry_ref["path"] == ref["path"].replace("-scope-candidates.json", ".json"), "Candidature does not match the version of the account")
    registry = read_reference(folder, registry_ref, r"progress-[a-f0-9]{64}\.json")
    packet = (root / PACKET).read_bytes()
    binding = registry["binding"]
    check_shape(binding, {"case_id", "target_id", "target_version"}, "The target in this case")
    require(catalog["schema"] == "eaief-incremental-scope-candidates-v1" and binding == pointer["binding"]
            and registry["dag_sha256"] == decode(packet)["dag_sha256"], "Candidates from other task charts or developments")
    items = catalog["items"]
    require(isinstance(items, list), "Could not close temporary folder: %s")
    seen = set()
    for item in items:
        check_shape(item, ROW_KEYS, "Incremental candidate")
        node = item["node_id"]
        require(isinstance(node, str) and re.fullmatch(r"S-SCOPE-W\d{2}-[A-Z]\d{2}", node)
                and node not in seen and node[2:] == item["scope_id"] and item["target"] == binding
                and item["status"] == "AWAIT_AUTHORITY" and item["operation"] and item["tested"]
                and item["limitations"], f"Could not close temporary folder: %s {node}")
        seen.add(node)
        for prefix, field in (("X-", "x_receipt"), ("R-", "r_receipt")):
            record = registry["records"].get(prefix + node[2:], {})
            require(record.get("status") == "ACCEPTED" and record["binding"] == binding
                    and record["subject_sha256"] == item["subject_sha256"]
                    and fingerprint(record) == item[field], f"{node} The independent technical receipt did not match")
            raw = record["evidence"]["raw"]
            require(isinstance(raw["path"], str) and re.fullmatch(r"additional-work/[a-f0-9]{64}/raw\.zip", raw["path"])
                    and sha256((folder / raw["path"]).read_bytes()).hexdigest() == raw["sha256"],
                    f"{node} of{prefix[0]}The original package summary is not consistent")
        review = read_reference(folder, record["evidence"]["review"], r"additional-work/[a-f0-9]{64}/review\.json")
        require(review["original_review"] == item["review_path"]
                and review["original_review_sha256"] == item["review_sha256"], f"{node} The original review did not match")
        raw = record["evidence"]["raw"]
        require(re.fullmatch(r"additional-work/[a-f0-9]{64}/raw\.zip", raw["path"])
                and raw["sha256"] == review["raw_sha256"], f"{node} _Other Organiser")
        with ZipFile(folder / raw["path"]) as sealed:
            for kind in ("subject", "review"):
                name = item[kind + "_path"]
                require(name in sealed.namelist() and sha256(sealed.read(name)).hexdigest() == item[kind + "_sha256"],
                        f"{node} of{kind}The original summary does not match")
    supplement_ref = None
    for path in sorted((root / SUPPLEMENTS).glob("supplement-*.json")):
        data = path.read_bytes()
        supplement = decode(data)
        if supplement["candidate_packet"] != ref:
            continue
        require(supplement_ref is None and supplement["binding"] == binding and supplement["registry"] == registry_ref
                and supplement["dag_sha256"] == registry["dag_sha256"], "The replacement does not match the candidate list or the case.")
        archive = supplement["archive"]
        require(isinstance(archive["path"], str) and re.fullmatch(SUPPLEMENTS.as_posix() + r"/original-members-\d+\.zip", archive["path"])
                and sha256((root / archive["path"]).read_bytes()).hexdigest() == archive["sha256"], "There’s a discrepancy between the original evidence wrapping summary")
        for item in items:
            for prefix, field in (("X-", "x_receipt"), ("R-", "r_receipt")):
                witness = supplement["records"].get(prefix + item["scope_id"], {})
                require(witness.get("receipt") == item[field] and witness.get("subject_sha256") == item["subject_sha256"],
                        "There's not a match between the completed test object or the receipt." + item["node_id"])
        supplement_ref = dict(path=path.relative_to(root).as_posix(), sha256=sha256(data).hexdigest())
    return dict(candidate_packet=ref, evidence_supplement=supplement_ref, binding=binding, registry_sha256=registry_ref["sha256"],
                dag_sha256=registry["dag_sha256"], packet_sha256=sha256(packet).hexdigest(), items=items)


def validate_incremental_decisions(path, *, root=ROOT, require_current=True):
    raw = Path(path).read_bytes()
    require(len(raw) <= MAX_BYTES, "Reply exceeding file limit")
    doc = decode(raw)
    top = {"schema", "packet_sha256", "dag_sha256", "candidate_packet", "registry_sha256", "binding", "evidence_supplement",
           "exported_at", "decisions"}
    check_shape(doc, top, "Response to the incremental range")
    require(doc["schema"] == SCHEMA, "Unknown Incremental Range Response Format")
    check_calendar(doc["exported_at"], STAMP, "exported_at")
    original = load_catalog(root, doc["candidate_packet"])
    for key in ("packet_sha256", "dag_sha256", "registry_sha256", "binding", "evidence_supplement"):
        require(doc[key] == original[key], f"Response to discrepancy {key}")
    current_ref = decode((root / DISPATCH / "current.json").read_bytes())["scope_candidates"]
    available = load_catalog(root) if require_current and current_ref != doc["candidate_packet"] else original
    snapshots = [{r["node_id"]: r for r in packet["items"]} for packet in (original, available)]
    rows = doc["decisions"]
    require(isinstance(rows, list) and 1 <= len(rows) <= len(original["items"]), "Please provide one or more decisions in this case.")
    seen = set()
    for row in rows:
        check_shape(row, ROW_KEYS | {"decision"}, "Project-by-scope decision")
        key = row["node_id"]
        require(isinstance(key, str) and key not in seen and row["decision"] in ("APPROVE", "RETURN", "DEFER", "REJECT"),
                "Duplication or invalidity of decisions")
        seen.add(key)
        signed = {k: row[k] for k in ROW_KEYS}
        require(all(key in snapshot and fingerprint(signed) == fingerprint(snapshot[key]) for snapshot in snapshots),
                f"{key} the receipt, actual test range or current status to be signed has been changed")
    return doc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        verified = validate_incremental_decisions(args.path)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps({r["node_id"]: r["decision"] for r in verified["decisions"]}))
