"""Verify an owner's decisions against the exact local development candidates."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

OPS = Path(__file__).resolve().parent
ROOT = OPS.parent
sys.path.insert(0, str(OPS))
from build_confirmation_data import SCOPE_BATCH
from check_confirmation import STAMP, check_calendar, check_shape, decode


def validate_owner_decisions(path, root=ROOT):
    doc = decode(Path(path).read_bytes())
    check_shape(doc, {"schema", "exported_at", "packet_sha256", "dag_sha256", "decisions"}, "Project development decisions")
    raw = (root / "evidence/admission/requests.json").read_bytes()
    packet = decode(raw)
    if (doc["schema"] != "eaief-owner-development-decisions-v1"
            or doc["packet_sha256"] != hashlib.sha256(raw).hexdigest()
            or doc["dag_sha256"] != packet["dag_sha256"]):
        raise ValueError("The development decision does not match the current confirmation package or taskchart")
    check_calendar(doc["exported_at"], STAMP, "exported_at")
    scopes = {row["node"].replace("X-", "S-", 1): row for row in packet["research"]}
    decisions = doc["decisions"]
    if not isinstance(decisions, list) or not 1 <= len(decisions) <= len(scopes):
        raise ValueError("Decide that the current candidate should be tied item by item.")
    seen = set()
    for row in decisions:
        check_shape(row, {"node_id", "scope_id", "batch", "subject_sha256", "operation", "decision"}, "Candidates")
        node = row["node_id"]
        if not isinstance(node, str) or node not in scopes or node in seen:
            raise ValueError("Candidate number unknown or duplicated")
        seen.add(node)
        s = scopes[node]
        actual = hashlib.sha256((root / s["subject"]["path"]).read_bytes()).hexdigest()
        if (row["scope_id"] != s["scope_id"] or row["operation"] != s["operation"]
                or row["batch"] != SCOPE_BATCH[node[2:]]
                or row["subject_sha256"] != s["subject"]["sha256"] or row["subject_sha256"] != actual
                or row["decision"] not in ("APPROVE", "RETURN", "DEFER")):
            raise ValueError(f"{node} Unsatisfactory candidate version, operation, batch or decision")
    return doc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        doc = validate_owner_decisions(args.path)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc!r}\n")
    print(json.dumps({r["node_id"]: r["decision"] for r in doc["decisions"]}, ensure_ascii=False))
