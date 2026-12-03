"""Check the frozen English S1 retrieval labels without consulting an index."""

import hashlib
import json
import re
import subprocess
import sys
from itertools import combinations
from pathlib import Path

import pytest

from tests.acceptance.test_source_datasets import generate

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("WP07-A8"), pytest.mark.case("S1-judgements")]


def test_committed_judgements_match_seed_and_editorial_assignments(tmp_path):
    root = tmp_path / "generated"
    generate(root, 41)
    frozen = Path(__file__).resolve().parents[2] / "datasets" / "s1-retrieval"
    for name in ("documents.json", "judgements.json"):
        assert (frozen / name).read_bytes() == (root / "S1" / "retrieval" / name).read_bytes()
    docs = json.loads((frozen / "documents.json").read_bytes())
    key = json.loads((frozen / "judgements.json").read_bytes())
    assert len({d["id"] for d in docs}) == len(docs) >= 200
    assert len({q["id"] for q in key["queries"]}) == len(key["queries"]) >= 60
    assert {d["standing"] for d in docs} == {"available", "superseded", "withdrawn"}
    assert any(d["acl"] for d in docs) and any(d["classification"] == "restricted" for d in docs)
    for question in key["queries"]:
        station, intent, *_ = question["id"].split("-")
        expected = {
            d["id"]
            for d in docs
            if d["station"].lower() == station
            and d["purpose"] == intent
            and d["genre"] in {"manual", "card"}
            and d["standing"] == "available"
            and not d["acl"]
            and d["classification"] == "public"
        }
        assert set(question["relevant"]) == expected
    withdrawn = {d["id"] for d in docs if d["purpose"] == "night bell"}
    assert withdrawn and all(not q["relevant"] for q in key["queries"] if q["id"] in withdrawn)
    indexed_words = {d["id"]: set(re.findall(r"[a-z]+", d["text"].lower())) for d in docs}
    for key_id, matching in (("archive-keywords", withdrawn), ("absent-keywords", set())):
        query = next(q for q in key["queries"] if q["id"] == key_id)
        terms = set(query["text"].split())
        assert {name for name, tokens in indexed_words.items() if tokens & terms} == matching
        assert query["relevant"] == []
    assert all(d["text"].isascii() for d in docs) and all(
        q["text"].isascii() for q in key["queries"]
    )


def test_q02_editions_are_seeded_disjoint_and_judged_from_commissions(tmp_path):
    datasets = Path(__file__).resolve().parents[2] / "datasets"
    vocabularies = []
    for edition in ("s1-retrieval", "q02-development", "q02-holdout"):
        folder = datasets / edition
        if edition.startswith("q02-"):
            name = edition.removeprefix("q02-")
            target = tmp_path / name
            subprocess.run(
                [
                    sys.executable,
                    str(datasets / "generate.py"),
                    "--q02-set",
                    name,
                    "--output",
                    str(target),
                ],
                check=True,
            )
            manifest = json.loads((target / "manifest.json").read_bytes())
            assert manifest["seed"] == {"development": 72117, "holdout": 93041}[name]
            assert (folder / "manifest.json").read_bytes() == (
                target / "manifest.json"
            ).read_bytes()
            for filename, checksum in manifest["files"].items():
                data = (folder / filename).read_bytes()
                assert data == (target / filename).read_bytes()
                assert hashlib.sha256(data).hexdigest() == checksum
        docs = json.loads((folder / "documents.json").read_bytes())
        questions = json.loads((folder / "judgements.json").read_bytes())["queries"]
        assert len(docs) == len({d["id"] for d in docs}) >= 200
        assert len(questions) == len({q["id"] for q in questions}) >= 60
        vocabularies.append(
            set(re.findall(r"[a-z0-9]+", " ".join(r["text"].lower() for r in docs + questions)))
        )
        for q in questions:
            site, intent, *_ = q["id"].split("-")
            assert set(q["relevant"]) == {
                d["id"]
                for d in docs
                if d["station"].lower() == site
                and d["purpose"] == intent
                and d["genre"] in {"manual", "card"}
                and d["standing"] == "available"
                and not d["acl"]
                and d["classification"] == "public"
            }
        for key, expected in (("archive-keywords", "withdrawn"), ("absent-keywords", None)):
            phrase = next(q["text"] for q in questions if q["id"] == key)
            matching = [
                d
                for d in docs
                if set(phrase.split()) & set(re.findall(r"[a-z]+", d["text"].lower()))
            ]
            assert {d["standing"] for d in matching} == ({expected} if expected else set())
    assert all(a.isdisjoint(b) for a, b in combinations(vocabularies, 2))
