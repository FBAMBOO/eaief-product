"""Replay the seeded S2 source readings through the real ingestion and public resolver."""

import json
from collections import Counter
from datetime import timedelta

import pytest

from eaief.kernel.canonical import canonical_json
from eaief.model import Evidence
from eaief.ports import transaction
from eaief.services.catalog import Binding
from tests.acceptance.test_source_datasets import generate
from tests.catalog.examples import Workshop, install_local_context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-04"),
    pytest.mark.case("T-AC04-R"),
]


@pytest.mark.parametrize("with_model", [False, True], ids=["without-model", "local-model"])
async def test_seeded_catalogue_readings(world, tmp_path, with_model):
    dataset = tmp_path / "fixture"
    generate(dataset, 41)
    raw_inputs = json.loads((dataset / "S2/catalogue-traps.json").read_bytes())
    answer = json.loads((dataset / "S2/catalogue-answer-key.json").read_bytes())["readings"]

    workshop = await Workshop(world).install()
    subject = raw_inputs["subject"]
    predicate = raw_inputs["attribute"]
    start = world.database.clock.now()
    if with_model:
        await install_local_context(workshop, tmp_path, start)

    def instant(tick):
        return start + timedelta(seconds=tick)

    binding = Binding.model_validate_json(
        canonical_json(
            workshop.binding.model_dump(mode="json") | {"valid_from": "start", "valid_until": "end"}
        )
    )
    docs = {}
    revisions = Counter()
    source_ids = {}
    ref = None
    for row in raw_inputs["readings"]:
        assert workshop.later() == instant(row["recorded_at"])
        locator = row["locator"]
        revisions[locator] += 1
        source_ids[locator + ".json", revisions[locator]] = row["id"]
        docs[locator] = {
            "subjects": [subject],
            "predicate": predicate,
            "conclusion": row["value"],
            "status": row["status"],
            "start": instant(row["valid_from"]).isoformat(),
            "end": instant(row["valid_until"]).isoformat()
            if row["valid_until"] is not None
            else None,
        }
        if ref is None:
            ref = await workshop.source(docs, [subject], predicate, binding=binding)
        else:
            ref = await workshop.sources.configure(
                world.request(), ref, workshop.configuration(docs), {}
            )
        await workshop.ingest(ref)
        expected_notices = 2 if with_model and row["id"] == "first" else 1
        assert await workshop.derive(ref) == expected_notices
        assert await workshop.derive(ref) == 0
    async with transaction(world.database.store, world.ctx, False) as unit:
        saved = await (await unit.repository(Evidence)).list()
        refs = {
            item.id: source_ids[item.locator, item.object_ref.revision]
            for item in saved
            if item.predicate == predicate
        }
        statuses = {item.id: item.record_status for item in saved if item.predicate == predicate}
    assert len(answer) == 30
    queries = tuple(
        (subject, predicate, instant(row["as_of"]), instant(row["known_at"])) for row in answer
    )
    delivered = await workshop.catalogue.resolve_history(world.request(), queries)
    for row, outcome in zip(answer, delivered, strict=True):
        all_refs = sorted(refs[w.id] for w in outcome.witnesses)
        support = sorted(refs[w.id] for w in outcome.witnesses if statuses[w.id] == "final")
        assert (outcome.kind, getattr(outcome, "value", None), support) == (
            row["outcome"],
            row["value"],
            row["witnesses"],
        )
        if (row["as_of"], row["known_at"]) == (1, 5):
            assert outcome.reason == "not_final" and all_refs == ["retraction"]
