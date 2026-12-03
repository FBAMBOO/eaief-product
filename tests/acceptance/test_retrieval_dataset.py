"""Check the frozen English S1 retrieval labels without consulting an index."""

import json
import re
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
