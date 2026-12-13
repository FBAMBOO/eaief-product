"""Recompute the S2 answer from the three independent source databases on each store."""

import json
from dataclasses import asdict

import pytest

from eaief.kernel.errors import InvalidValue
from eaief.model import Evidence, InformationObject, Relation
from eaief.ports import transaction
from eaief.ports.source_manifest import byte_address

pytestmark = [
    pytest.mark.acceptance,
    pytest.mark.anyio,
    pytest.mark.ac("AC-01"),
    pytest.mark.case("T-AC01-P"),
]


@pytest.mark.parametrize("with_model", [False, True], ids=["without-model", "local-model"])
async def test_s2_metric_and_components_at_both_knowledge_times(world, tmp_path, with_model):
    from tests.catalog.metrics import load_metric

    w, tick, stations, east, relation, path, model, document = await load_metric(
        world, tmp_path, with_model
    )
    key = json.loads((tmp_path / "scenario" / "S2" / "answer-key.json").read_bytes())
    assert east == key["entity"]
    station = key["entity"]

    async def metric(period, known):
        result = await w.catalogue.metric(
            world.request(), station, "sample-count", tick(period), tick(known)
        )
        assert result.kind == "fact" and result.witnesses
        return result.value

    p1, p2, corrected = await metric(1, 3), await metric(2, 2), await metric(2, 3)
    assert (p1, p2, corrected) == (
        key["period_1"],
        key["as_known_at_period_2"],
        key["as_known_at_period_3"],
    )
    accepted1 = (await w.resolve(station, "accepted", tick(1), tick(3))).value
    assert corrected - p1 == key["change_at_period_3"] and corrected - p2 == key["late_correction"]
    assert {"accepted_change": corrected - accepted1, "definition_change": accepted1 - p1} == key[
        "components"
    ]
    missing = await w.catalogue.metric(world.request(), station, "missing", tick(2), tick(3))
    assert (missing.kind, missing.reason) == ("unknown", "no_record")
    if with_model:
        outcome = await w.catalogue.relations(
            world.request(), stations[0], "neighbour", tick(2), tick(3)
        )
        assert outcome.kind == "fact" and len(outcome.value) == len(outcome.witnesses) == 1
        async with transaction(world.database.store, world.ctx, False) as unit:
            ev = await (await unit.repository(Evidence)).get(outcome.witnesses[0])
            info = await (await unit.repository(InformationObject)).get(ev.object_ref)
            (record,) = await (await unit.repository(Relation)).list()
        raw = await w.sources.archive.blobs.get(world.ctx, info.provenance.content_digest)
        assert (ev.locator, byte_address(raw), json.loads(raw)["relations"][0]) == (
            "model.json#/relations/0",
            info.provenance.content_digest,
            relation,
        )
        from eaief.kernel.refs import Ref

        ref = Ref("relation", record.id, record.revision, record.tenant)
        assert outcome.value == [asdict(ref)]
        edge = await w.catalogue.read_relation(world.request(), ref, tick(2), tick(3))
        assert edge.value["predicate"] == "neighbour" and edge.witnesses == (outcome.witnesses[0],)
        assert (
            await w.catalogue.relations(world.request(), stations[1], "neighbour", tick(2), tick(3))
        ).reason == "no_record"
        path.write_text(
            json.dumps(document | {"$ref": "https://example.invalid/model.json"}), encoding="utf-8"
        )
        with pytest.raises(InvalidValue):
            await w.catalogue.import_semantic_model(world.request(), model, path.name)
        assert (
            await w.catalogue.read_relation(world.request(), ref, tick(2), tick(3))
        ).reason == "witness_withheld"
