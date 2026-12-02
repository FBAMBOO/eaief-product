"""Recompute the S2 answer from the three independent source databases on each store."""

import json
import sqlite3
from dataclasses import asdict
from datetime import timedelta

import pytest

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import AuthorityScope, Evidence, InformationObject, JsonObject, Relation
from eaief.model.state_machines import SourceState
from eaief.ports import transaction
from eaief.ports.source_manifest import byte_address
from eaief.services.catalog import Binding
from tests.acceptance.test_source_datasets import generate
from tests.catalog.examples import Workshop, builtin_binding, finding

pytestmark = [
    pytest.mark.acceptance,
    pytest.mark.anyio,
    pytest.mark.ac("AC-01"),
    pytest.mark.case("T-AC01-P"),
]


async def local_source(w, root, subjects, predicates):
    world = w.world
    source = await w.sources.register(
        world.request(),
        world.target("source", "src"),
        "filesystem",
        JsonObject({"root": str(root)}),
        {},
        AuthorityScope(domain="Workshop", subjects=tuple(subjects), predicates=tuple(predicates)),
        "public",
    )
    for state in (SourceState.VALIDATED, SourceState.ACTIVE):
        source = await w.sources.transition(world.request(), source, state)
    return source


@pytest.mark.parametrize("with_model", [False, True], ids=["without-model", "local-model"])
async def test_s2_metric_and_components_at_both_knowledge_times(world, tmp_path, with_model):
    root = tmp_path / "scenario"
    generate(root, 41)
    data = root / "S2"
    key = json.loads((data / "answer-key.json").read_bytes())
    with sqlite3.connect(":memory:") as db:
        for doc in ("entities", "definitions", "observations"):
            db.executescript((data / (doc + ".sql")).read_text())
        stations = [r[0] for r in db.execute("SELECT entity_id FROM stations")]
        rules = list(
            db.execute("SELECT metric,starts,definition FROM metric_versions ORDER BY starts")
        )
        rows = list(db.execute("SELECT * FROM readings ORDER BY recorded,entity_id"))
    w = await Workshop(world).install()
    base = world.database.clock.now()

    def tick(n):
        return base + timedelta(seconds=10 * n)

    def clock(n):
        world.database.clock.set(tick(n) - timedelta(seconds=1))

    def span(begin, end=None):
        return {
            "valid_from": tick(begin).isoformat(),
            "valid_until": tick(end).isoformat() if end else None,
        }

    definition = builtin_binding(world.ctx.tenant, "definition")
    fields = Binding.model_validate_json(
        canonical_json(
            w.binding.model_dump(mode="json") | {"valid_from": "start", "valid_until": "end"}
        )
    )
    names = {
        "accepted only": ["accepted"],
        "accepted plus provisional": ["accepted", "provisional"],
    }
    docs = [
        {
            "subjects": [m],
            "predicate": "definition",
            "status": "final",
            "conclusion": {"terms": names[text]},
            **span(n, rules[i + 1][1] if i + 1 < len(rules) else None),
        }
        for i, (m, n, text) in enumerate(rules)
    ]
    clock(1)
    typed = await w.source(
        {"definitions": docs}, [r[0] for r in rules], "definition", binding=definition
    )
    await w.ingest(typed)
    await w.catalogue.derive(world.request(), typed, definition.type_key)
    if with_model:
        local = tmp_path / "model"
        local.mkdir()
        relation = {
            "subjects": stations,
            "predicate": "neighbour",
            "status": "final",
            "conclusion": {"source": stations[0], "target": stations[1]},
            **span(1),
        }
        document = {"version": 1, "definitions": docs, "relations": [relation]}
        path = local / "model.json"
        path.write_text(json.dumps(document))
        model = await local_source(w, local, [*stations, rules[0][0]], ["definition", "neighbour"])
        imported = await w.catalogue.import_semantic_model(world.request(), model, path.name)
        assert imported.unpack() == {"accepted": True, "definitions": 2, "relations": 1}
    source = None
    records = {}
    for n in (1, 2, 3):
        clock(n)
        for station, period, k, accepted, provisional in rows:
            if k != n:
                continue
            for attr, val in [("accepted", accepted), ("provisional", provisional)]:
                records[f"{station}-{period}-{attr}"] = finding((station,), val) | {
                    "predicate": attr,
                    "start": tick(period).isoformat(),
                    "end": tick(period + 1).isoformat(),
                }
        if source:
            source = await w.sources.configure(
                world.request(), source, w.configuration(records), {}
            )
        else:
            source = await w.source(records, stations, ("accepted", "provisional"), binding=fields)
        await w.ingest(source)
        while await w.derive(source):
            pass
    world.database.clock.set(tick(4))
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
        path.write_text(json.dumps(document | {"$ref": "https://example.invalid/model.json"}))
        with pytest.raises(InvalidValue):
            await w.catalogue.import_semantic_model(world.request(), model, path.name)
        assert (
            await w.catalogue.read_relation(world.request(), ref, tick(2), tick(3))
        ).reason == "witness_withheld"
