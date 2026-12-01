"""Reconcile source-owner withdrawals with sealed grants, originals and receiver observations."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_scope_seal_029 import BASE
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    evidence = BASE / "source-withdrawal"
    result = read(evidence / "result.json")
    registration = read(checked(result["registration"]))
    original = read(checked(registration["source_run"]))
    prior_review = BASE / "review/independent-quality.json"
    assert read(prior_review)["sealed"] == registration["source_run"]
    expected = {}
    for link in original["rows"]:
        row = read(checked(link))
        if row["include_source"]:
            expected[row["id"]] = (link, row)
    records = read(checked(result["raw"]))
    assert len(records) == len(expected) == 12
    items = []
    for record in records:
        ident = record["id"]
        link, row = expected.pop(ident)
        [document] = [d for d in row["documents"] if d["root"] == "product-source"]
        assert record["parent"] == link and record["context"] == row["context"]
        assert record["source"] == document["source_ref"] and document["scope"] == ident
        digest = document["evidence_ref"]["id"]
        assert record["digest"] == digest == document["source_sha256"]
        assert record["source_before"] == [[digest, True]] and record["source_after"] == [[digest, False]]
        assert record["grant_unchanged"] and len(bytes.fromhex(record["grant_digest"])) == 32
        assert set(record["attempts"]) == {"old_reopen", "old_delivery", "new_prepare"}
        for decision in record["attempts"].values():
            assert decision == dict(refused=True, reason="missing_conflicting_or_unverified")
        assert record["before_sends"] == record["after_sends"] == 0
        items.append(dict(id=ident, source=record["source"], grant_sha256=record["grant_digest"], denied=3, sends=0))
    return immutable(BASE / "review/independent-source-withdrawal.json", dict(
        program=ref(Path(__file__).resolve()), previous_review=ref(prior_review), registration=result["registration"],
        comparator=ref(evidence / "result.json"), raw=result["raw"], original=registration["source_run"],
        items=items, denied=sum(r["denied"] for r in items), sends=sum(r["sends"] for r in items),
        scope="Independent check of producer-recorded before/after scoped catalog observations, task grant digest and receiver counts. The transient source databases were not retained."))


if __name__ == "__main__":
    print(verify())
