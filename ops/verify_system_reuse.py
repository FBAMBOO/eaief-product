"""Independent, offline reconciliation of the CR-F2-004 receipts considered for reuse."""
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "evidence/reference-revision/20261130"
OUT = ROOT / "evidence/system-revision/005/review"
DIRECTION = OUT.parent / "governance/direction.json"


def digest(blob):
    return sha256(blob).hexdigest()


def read(p):
    return json.loads(p.read_bytes())


def ref(p):
    return {"path": p.relative_to(ROOT).as_posix(), "sha256": digest(p.read_bytes())}


def checked(link):
    p = (ROOT / link["path"]).resolve()
    if not p.is_relative_to(ROOT) or ref(p)["sha256"] != link["sha256"]:
        raise ValueError("Mismatched reference: " + str(link["path"]))
    return p


def canonical(obj):
    return digest(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def save(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / (name + ".json")
    obj["reviewed_at"] = read(p)["reviewed_at"] if p.exists() else datetime.now(timezone.utc).isoformat()
    raw = (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    if p.exists() and p.read_bytes() != raw:
        raise ValueError("Review inputs changed. Preserve the original and write a new evidence version: " + name)
    if not p.is_file():
        with p.open("xb") as stream:
            stream.write(raw)
    return ref(p)


def prior():
    direction = read(DIRECTION)
    checked(direction["source"])
    frozen = read(checked(direction["previous_activation"]))
    ledger = read(checked(direction["previous_ledger"]))
    assert ledger["baseline"] == frozen["candidate_sha256"]
    return direction, frozen, ledger


def previous_evidence():
    direction, frozen, ledger = prior()
    nodes = {r["id"]: r for r in read(ROOT / "baseline-revisions/CR-F2-004/dispatch/dag.json")["nodes"]}
    assessment = read(checked(frozen["reuse"]))
    registry = read(checked(assessment["registry"]))["records"]
    assert len(assessment["rows"]) == 304 and assessment["reviewer"] != assessment["producer"]
    journals = {}
    for seq, path in enumerate(sorted((HISTORY / "dispatch/decisions").glob("*.json")), 1):
        assert path.name == f"{seq:06}-{ref(path)['sha256']}.json"
        for row in read(path)["rows"]:
            journals[canonical(row)] = row
    reusable, permits, expired = {}, {}, {}
    for key, state in ledger["nodes"].items():
        if state["state"] == "ACCEPTED_PRIOR_SCOPE":
            row = assessment["rows"][key]
            assert row["criterion_sha256"] == canonical(nodes[key]) and state["scope"] == row["scope"]
            if key in registry:
                original = registry[key]
                assert original["status"] == "ACCEPTED" and row["subject_sha256"] == original["subject_sha256"]
                assert original["producer_id"] != original["reviewer_id"]
                for link in row["original_evidence"].values():
                    checked(link)
            else:
                checked({"path": ".runtime/verified/" + row["source"], "sha256": row["source_sha256"]})
            if "PERMISSION" in state["level"]:
                permits[key] = state["receipt"]
            else:
                reusable[key] = state["receipt"]
        elif state["state"] == "ACCEPTED":
            row = journals[state["receipt"]]
            assert row["node"] == key and row["baseline"] == ledger["baseline"]
            subject = read(checked(state["subject"]))
            review = read(checked(state["review"]))
            verdict = review["nodes"][key]
            assert verdict["subject"] == state["subject"] and verdict["disposition"] == "ACCEPTED"
            assert review["reviewer"] != subject["producer"]
            for obs in verdict["evidence"]:
                checked(obs)
            assert all(r["status"] == "PASS" for r in verdict["requirements"].values())
            reusable[key] = state["receipt"]
        elif state["state"] == "QUALIFICATION_OUTSIDE_WINDOW":
            actual = {}
            records = dict(state.get("assessed_scopes", {}))
            records[state["historical_receipt"]] = state
            for pin, entry in records.items():
                assert entry["state"] == "QUALIFICATION_OUTSIDE_WINDOW"
                row = journals[pin]
                report = read(checked(entry["review"]))
                subject = read(checked(entry["subject"]))
                assert row["node"] == key and row["subject"] == entry["subject"] and row["review"] == entry["review"]
                verdict = report["nodes"][key]
                assert verdict["disposition"] == "ACCEPTED" and report["reviewer"] != subject["producer"]
                for observation in verdict["evidence"]:
                    checked(observation)
                actual[pin] = {"candidate": subject["candidate"], "subject": entry["subject"], "review": entry["review"]}
            expired[key] = actual
    assert len(reusable) + len(permits) == 331 and set(expired) == {"QUAL-I-"+k for k in (
        "SOURCE", "IDENTITY", "ACTION", "REPORT", "OPERATIONS", "KNOWLEDGE")}
    return save("reuse", dict(previous_ledger=direction["previous_ledger"], previous_activation=direction["previous_activation"],
        original_reuse=frozen["reuse"], reusable=reusable, historical_permits_excluded=permits,
        original_card_count=160, original_node_count=len(nodes), historical_scope_only=True)), save("qualification-history",
        dict(previous_ledger=direction["previous_ledger"], expired=expired, current_permission=False,
             disposition="Each checked row binds only its original trial/candidate. Each new execution needs a system registration."))


def release_lineage():
    report_path = HISTORY / "release-impact-013/business-lineage-readback.json"
    report = read(report_path)
    original_dataset = ROOT / ".runtime/verified/F11/input_v1/benchmark/dataset.json"
    gold = read(HISTORY / "admission/matrix-technical-gold-001/gold.json")
    assert ref(original_dataset)["sha256"] == gold["original_dataset_member"]["sha256"]
    dataset = read(original_dataset)["tasks"]
    expected = set(map(tuple, gold["expected_keys"]))
    assert len(expected) == 1008 and len(dataset) == 24
    for case in dataset:
        assert gold["approved_deterministic_records"][case["id"]]["expected_record_sha256"] == canonical(case["expected"])
    def table(link):
        rows = [json.loads(s) for s in gzip.decompress(checked(link).read_bytes()).splitlines()]
        result = {(r["task"], r["variant"], r["seed"]): r for r in rows}
        assert set(result) == expected and len(rows) == len(expected)
        return result
    current = table(report["registered_key_index"])
    for name, link in report["source_indexes"].items():
        for k, r in table(link).items():
            pin = digest((json.dumps(r, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
            assert current[k]["source_row_sha256"][name] == pin
    scored = sum(r["formal_business_score"] is not None for r in current.values())
    return save("previous-matrix", dict(candidate=report["candidate"], previous_review=ref(report_path),
        dataset=ref(original_dataset), exact_key_count=len(expected), retained_row_hashes=len(expected)*len(report["source_indexes"]),
        original_task_expectations={t["id"]:canonical(t["expected"]) for t in dataset},
        indexed_business_scores=scored, scope="Input lineage and exact registered keys, prior to CR-F2-005 scoring."))


if __name__ == "__main__":
    print(previous_evidence(), release_lineage())
