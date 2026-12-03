"""Read the delivered files independently, including all three SQL sources."""

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("WP05-A7"), pytest.mark.case("seeded-sources")]
GENERATOR = Path(__file__).resolve().parents[2] / "datasets" / "generate.py"


def generate(path, seed):
    subprocess.run([sys.executable, GENERATOR, "--output", path, "--seed", str(seed)], check=True)


def read(path):
    return json.loads(path.read_bytes())


@pytest.mark.parametrize("seed", [41, -13])
def test_reproducible_corpus_and_sources_with_manifest(tmp_path, seed):
    trees = []
    for name, value in (("first", seed), ("repeat", seed), ("different", seed + 1)):
        root = tmp_path / name
        generate(root, value)
        files = {
            p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()
        }
        for dataset in ("S1", "S2"):
            manifest = read(root / dataset / "manifest.json")
            hashes = {
                p.removeprefix(dataset + "/"): hashlib.sha256(b).hexdigest()
                for p, b in files.items()
                if p.startswith(dataset + "/") and p != dataset + "/manifest.json"
            }
            assert manifest["id"] == dataset and manifest["seed"] == value
            assert hashes == manifest["files"]
            independent_bytes = (json.dumps(hashes, sort_keys=True, indent=2) + "\n").encode(
                "ascii"
            )
            assert (
                manifest["content_digest"]
                == "sha256:" + hashlib.sha256(independent_bytes).hexdigest()
            )
        trees.append(files)
    assert trees[0] == trees[1] and trees[0] != trees[2]
    existing = subprocess.run(
        [sys.executable, GENERATOR, "--output", tmp_path / "first"], capture_output=True
    )
    assert existing.returncode and b"Choose a new output directory" in existing.stderr
    subprocess.run([sys.executable, GENERATOR, "--check"], check=True)


def test_case_041_requires_both_subjects_authority_status_and_conclusion(tmp_path):
    root = tmp_path / "examples"
    generate(root, 81)
    s1 = root / "S1"
    records = read(s1 / "corpus/findings.json")
    key = read(s1 / "answer-key.json")
    catalog = read(s1 / "catalog.json")
    assert {"file": "notice-fields.json", "status": "active"} in catalog
    notice = read(s1 / "corpus/notice-fields.json")
    assert (
        notice["authority"] == "sample-review-panel"
        and notice["metadata"]["classification_ceiling"] == "internal"
    )
    assert {"superseded", "withdrawn", "active"} == {r["status"] for r in catalog}
    assert all((s1 / "corpus" / row["file"]).is_file() for row in catalog)
    standing = {r["id"]: r for r in key["record_standing"]}
    assert len(standing) == len(records)
    for record in records:
        assert standing[record["id"]] == {
            f: record[f] for f in ("id", "subjects", "authority", "status")
        }
    questions = {q["id"]: q for q in key["questions"]}
    for id_, outcome, conclusion in (
        ("041", "withheld", None),
        ("041-positive", "delivered", "approved"),
    ):
        q = questions[id_]
        assert all(subject in q["question"] for subject in q["subjects"])
        applicable = [
            r
            for r in records
            if set(r["subjects"]) == set(q["subjects"])
            and r["authority"] == q["required_authority"]
            and r["status"] == "final"
            and r["predicate"] == q["predicate"]
        ]
        assert [r["id"] for r in applicable] == q["support"]
        assert ([r["conclusion"] for r in applicable] or [None]) == [conclusion]
        assert q["expected"] == outcome and q["supported_conclusion"] == conclusion
    assert questions["041"]["subjects"] != questions["041-positive"]["subjects"]
    for case in ("retention", "first-day"):
        q = questions[case]
        passages = [(s1 / "corpus" / f).read_text(encoding="utf-8") for f in q["support"]]
        if case == "retention":
            assert f"{q['expected']} days" in passages[0]
        else:
            assert (
                q["expected"] == "conflict"
                and "first day" in passages[0]
                and "second day" in passages[1]
            )
    assert questions["temperature"]["support"] == []


def test_three_sql_sources_versioned_metric_and_late_correction(tmp_path):
    root = tmp_path / "examples"
    generate(root, 23)
    s2 = root / "S2"
    key = read(s2 / "answer-key.json")
    from contextlib import closing

    with closing(sqlite3.connect(":memory:")) as db:
        for path in sorted(s2.glob("*.sql")):
            with closing(sqlite3.connect(tmp_path / path.stem)) as source:
                source.executescript(path.read_text(encoding="ascii"))
            db.execute(f"ATTACH DATABASE ? AS {path.stem}", (str(tmp_path / path.stem),))
        assert {name for _, name, _ in db.execute("PRAGMA database_list")} == {
            "main",
            "entities",
            "definitions",
            "observations",
        }
        ids = [
            r[0]
            for r in db.execute(
                "SELECT entity_id FROM stations WHERE local_key='kiln' ORDER BY entity_id"
            )
        ]
        assert ids == key["ambiguous_key"]["kiln"]
        (entity,) = db.execute(
            "SELECT entity_id FROM stations WHERE local_key='kiln' AND district='east'"
        ).fetchone()
        assert entity == key["entity"]

        def measure(period, knowledge_time):
            accepted, provisional = db.execute(
                "SELECT accepted, provisional FROM readings WHERE entity_id=? AND period=? AND recorded<=? ORDER BY recorded DESC LIMIT 1",
                (entity, period, knowledge_time),
            ).fetchone()
            (definition,) = db.execute(
                "SELECT definition FROM metric_versions WHERE starts<=? AND metric='sample-count' ORDER BY starts DESC LIMIT 1",
                (period,),
            ).fetchone()
            return (
                accepted
                + {"accepted plus provisional": provisional, "accepted only": 0}[definition]
            )

        first, early, final = measure(1, 1), measure(2, 2), measure(2, 3)
        assert [first, early, final] == [
            key["period_1"],
            key["as_known_at_period_2"],
            key["as_known_at_period_3"],
        ]
        accepted = dict(
            db.execute(
                "SELECT period, accepted FROM readings WHERE entity_id=? AND recorded IN (1, 3)",
                (entity,),
            )
        )
        assert key["components"] == {
            "accepted_change": accepted[2] - accepted[1],
            "definition_change": accepted[1] - first,
        }
        assert final - early == key["late_correction"] > 0
        assert sum(key["components"].values()) == key["change_at_period_3"] == final - first < 0


def test_reference_gate_rejects_changed_manifest_digest_and_accepts_control(tmp_path):
    program = tmp_path / "generate.py"
    shutil.copyfile(GENERATOR, program)
    reference = GENERATOR.with_name("reference-digests.json")
    checked = tmp_path / reference.name
    original = read(reference)
    checked.write_text(json.dumps(original | {"S1": original["S2"]}), encoding="ascii")
    result = subprocess.run([sys.executable, program, "--check"], capture_output=True)
    assert result.returncode and b"differ from the reviewed reference" in result.stderr
    shutil.copyfile(reference, checked)
    subprocess.run([sys.executable, program, "--check"], check=True)
