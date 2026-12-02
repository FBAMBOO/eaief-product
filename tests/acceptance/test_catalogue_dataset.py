"""Read the generated S2 history independently, including ambiguous and supported identities."""

import json
from itertools import combinations

import pytest

from tests.acceptance.test_source_datasets import generate

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("WP06-A8"), pytest.mark.case("S2-traps")]


@pytest.fixture(params=[41, -13])
def traps(tmp_path, request):
    target = tmp_path / "scenarios"
    generate(target, request.param)
    s2 = target / "S2"
    return (
        json.loads((s2 / "catalogue-traps.json").read_bytes()),
        json.loads((s2 / "catalogue-answer-key.json").read_bytes()),
    )


def test_identity_key_covers_every_pair_and_reassignment(traps):
    data, key = traps
    entities = {(e["namespace"], e["local_key"]): e for e in data["entities"]}
    east, west, movable, fixed, start, middle, end = (
        entities[ns, name]["id"]
        for ns, name in [
            ("east", "kiln"),
            ("west", "kiln"),
            ("ledger", "movable"),
            ("archive", "fixed"),
            ("chain", "start"),
            ("chain", "middle"),
            ("chain", "end"),
        ]
    )
    assert entities["east", "kiln"]["display_name"] == entities["west", "kiln"]["display_name"]
    (proposal,) = (r for r in data["equivalences"] if r["basis"] == "proposal")
    assert {proposal["left"], proposal["right"]} == {east, west} and proposal["confidence"] == 1
    identifiers = {e["id"] for e in entities.values()}
    for sample in key["identity"]:
        at, known = sample["as_of"], sample["known_at"]
        # Ground truth is authored from physical assignments, independent of the generator's graph.
        east_group = {east}
        west_group = {west}
        groups = [east_group, west_group]
        ambiguous = set()
        if at >= 1 and known >= 1:
            east_group.add(fixed)
            if at < 3:
                east_group.add(movable)
            elif known >= 4:
                west_group.add(movable)
            if known < 4:
                groups.append({start, middle, end})
            else:
                ambiguous = set(combinations(sorted([start, middle, end]), 2))
        linked = {pair for group in groups for pair in combinations(sorted(group), 2)}
        distinct = set(combinations(sorted(identifiers), 2)) - linked - ambiguous
        if ambiguous:
            distinct.add(tuple(sorted([start, end])))
        assert list(map(tuple, sample["linked"])) == sorted(linked)
        assert list(map(tuple, sample["distinct"])) == sorted(distinct)
        assert list(map(tuple, sample["ambiguous"])) == sorted(ambiguous)
        for name in ("Kiln", "kiln ", "\u212ailn"):
            assert tuple(sorted([east, entities["east", name]["id"]])) in distinct


def test_reading_key_keeps_both_witnesses_and_does_not_revive_a_predecessor(traps):
    data, key = traps
    by_id = {r["id"]: r for r in data["readings"]}
    results = {(r["as_of"], r["known_at"]): r for r in key["readings"]}
    assert set(results) == {(v, k) for v in range(5) for k in range(6)}
    for (at, known), result in results.items():
        expected = []
        if at >= 3 and known >= 2:
            expected.append("adjacent")
        if 1 <= at < 3 and 1 <= known < 4:
            expected.append("first")
        if 1 <= at < 3 and known == 4:
            expected.append("correction")
        if at == 2 and known >= 3:
            expected.append("overlap")
        values = {by_id[identifier]["value"] for identifier in expected}
        assert result["witnesses"] == sorted(expected)
        assert result["outcome"] == {0: "unknown", 1: "fact", 2: "conflict"}[len(values)]
        assert result["value"] == (values.pop() if len(values) == 1 else None)
    assert results[2, 3]["outcome"] == "conflict"
    assert results[2, 4]["witnesses"] == ["correction", "overlap"]
    assert results[1, 5]["outcome"] == "unknown"
    assert results[2, 5]["witnesses"] == ["overlap"]
