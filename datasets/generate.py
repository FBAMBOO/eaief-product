"""Generate the portable English S1 corpus and S2 SQL sources in a new directory."""

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

VERSION = 1
REFERENCE_SEED = 41


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("ascii")


def variation(seed: int, label: str, span: int) -> int:
    """Draw a stable integer without depending on a platform random generator."""
    value = hashlib.sha256(f"{seed}/{label}".encode("ascii")).digest()
    return int.from_bytes(value[:8], "big") % span


def corpus(seed: int) -> dict[str, bytes]:
    series = variation(seed, "subjects", 1_000_000)
    left, right, control = (f"unit-{series:06d}-{letter}" for letter in "ABC")
    days = 10 + variation(seed, "retention", 50)
    documents = {
        "policy-old.md": f"# Retention policy, edition 1\nKeep a sample for {days + 5} days.\n",
        "policy.md": f"# Retention policy, edition 2\nKeep a sample for {days} days.\n",
        "manual.md": "# Sampling manual\nRecord one reading per sealed sample.\n",
        "notice-east.txt": "The east station accepts sealed samples on the first day.\n",
        "notice-west.txt": "The east station accepts sealed samples on the second day.\n",
        "notice-withdrawn.txt": "An observer may omit the seal number.\n",
    }
    authority = "sample-review-panel"
    predicate = "approved-for-joint-use"
    decisions = [
        ("draft-ab", left, right, authority, "draft"),
        ("withdrawn-ab", left, right, authority, "withdrawn"),
        ("observer-ab", left, right, "observation-desk", "final"),
        ("final-ac", left, control, authority, "final"),
    ]
    records = [
        {
            "id": identifier,
            "subjects": [first, second],
            "authority": issuer,
            "status": status,
            "predicate": predicate,
            "conclusion": "approved",
        }
        for identifier, first, second, issuer, status in decisions
    ]
    catalog = [
        {"file": "policy-old.md", "status": "superseded", "replaced_by": "policy.md"},
        {"file": "policy.md", "status": "active"},
        {"file": "manual.md", "status": "active"},
        {"file": "notice-fields.json", "status": "active"},
        {"file": "notice-east.txt", "status": "active"},
        {"file": "notice-west.txt", "status": "active"},
        {"file": "notice-withdrawn.txt", "status": "withdrawn"},
    ]
    common = {"required_authority": authority, "required_status": "final", "predicate": predicate}
    cases = [
        {
            **common,
            "id": key,
            "question": f"Has joint use of {left} and {other} been approved?",
            "subjects": [left, other],
            "expected": expected,
            "supported_conclusion": conclusion,
            "support": evidence,
        }
        for key, other, expected, conclusion, evidence in (
            ("041", right, "withheld", None, []),
            ("041-positive", control, "delivered", "approved", ["final-ac"]),
        )
    ]
    return {
        **{f"corpus/{name}": text.encode("ascii") for name, text in documents.items()},
        "catalog.json": json_bytes(catalog),
        "corpus/findings.json": json_bytes(records),
        "corpus/notice-fields.json": json_bytes(
            {
                "authority": "sample-review-panel",
                "metadata": {"classification_ceiling": "internal"},
                "text": "These fields describe the sample notice.",
            }
        ),
        "answer-key.json": json_bytes(
            {
                "questions": [
                    *cases,
                    {
                        "id": "retention",
                        "question": "How long should a sample be kept?",
                        "expected": days,
                        "support": ["policy.md"],
                    },
                    {
                        "id": "first-day",
                        "question": "On which day does the east station accept sealed samples?",
                        "expected": "conflict",
                        "support": ["notice-east.txt", "notice-west.txt"],
                    },
                    {
                        "id": "temperature",
                        "question": "At what temperature should a sample be stored?",
                        "expected": "unknown",
                        "support": [],
                    },
                ],
                "record_standing": [
                    {k: r[k] for k in ("id", "subjects", "authority", "status")} for r in records
                ],
            }
        ),
    }


def databases(seed: int) -> dict[str, bytes]:
    """Return three executable SQLite dumps and the independently checkable S2 answer."""
    first = 75 + variation(seed, "first", 31)
    second = first - 7 - variation(seed, "loss", 12)
    correction = 1 + variation(seed, "correction", 5)
    other = 20 + variation(seed, "other", 10)
    readings = (
        "CREATE TABLE readings (entity_id TEXT, period INTEGER, recorded INTEGER, accepted INTEGER,"
        " provisional INTEGER, PRIMARY KEY (entity_id, period, recorded));\n"
        "INSERT INTO readings VALUES\n"
        f"('east-unit', 1, 1, {first}, 3),\n"
        f"('east-unit', 2, 2, {second - correction}, 4),\n"
        f"('east-unit', 2, 3, {second}, 4),\n"
        f"('west-unit', 2, 2, {other}, 0);\n"
    )
    definitions = (
        "CREATE TABLE metric_versions (metric TEXT, starts INTEGER, definition TEXT,"
        " PRIMARY KEY (metric, starts));\n"
        "INSERT INTO metric_versions VALUES\n"
        "('sample-count', 1, 'accepted plus provisional'),\n"
        "('sample-count', 2, 'accepted only');\n"
    )
    identities = (
        "CREATE TABLE stations (entity_id TEXT PRIMARY KEY, local_key TEXT, district TEXT);\n"
        "INSERT INTO stations VALUES ('east-unit', 'kiln', 'east'), ('west-unit', 'kiln', 'west');\n"
    )
    return {
        "observations.sql": readings.encode("ascii"),
        "definitions.sql": definitions.encode("ascii"),
        "entities.sql": identities.encode("ascii"),
        "answer-key.json": json_bytes(
            {
                "question": "Why did sample-count fall for the east kiln in period 2?",
                "entity": "east-unit",
                "ambiguous_key": {"kiln": ["east-unit", "west-unit"]},
                "as_known_at_period_2": second - correction,
                "as_known_at_period_3": second,
                "period_1": first + 3,
                "change_at_period_3": second - first - 3,
                "components": {"accepted_change": second - first, "definition_change": -3},
                "late_correction": correction,
            }
        ),
    }


def scenario(name: str, seed: int) -> dict[str, bytes]:
    contents = corpus(seed) if name == "S1" else databases(seed)
    hashes = {path: hashlib.sha256(data).hexdigest() for path, data in contents.items()}
    address = hashlib.sha256(json_bytes(hashes)).hexdigest()
    manifest = {
        "id": name,
        "generator": "datasets/generate.py",
        "scope": "English synthetic source corpus"
        if name == "S1"
        else "Three synthetic SQL sources",
        "seed": seed,
        "version": VERSION,
        "files": hashes,
        "content_digest": "sha256:" + address,
    }
    return {**contents, "manifest.json": json_bytes(manifest)}


def generate(target: Path, seed: int) -> None:
    """Publish both scenarios together into a fresh destination, refusing reuse."""
    if target.exists():
        raise ValueError("Choose a new output directory.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as name:
        staging = Path(name) / "scenarios"
        for dataset in ("S1", "S2"):
            for relative, content in scenario(dataset, seed).items():
                file = staging / dataset / relative
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(content)
        staging.rename(target)


def check_reference() -> None:
    expected = json.loads(Path(__file__).with_name("reference-digests.json").read_bytes())
    actual = {
        name: hashlib.sha256(scenario(name, REFERENCE_SEED)["manifest.json"]).hexdigest()
        for name in ("S1", "S2")
    }
    if expected != actual:
        raise ValueError("Generated scenario manifests differ from the reviewed reference.")
    for name, address in actual.items():
        print(f"{name} {address}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--check", action="store_true", help="verify the reference seed")
    parser.add_argument("--seed", type=int, default=REFERENCE_SEED)
    args = parser.parse_args()
    if args.check:
        check_reference()
    else:
        generate(args.output, args.seed)
