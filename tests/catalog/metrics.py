"""Load generated observations up to a stated knowledge time, without the answer key."""

import json
import sqlite3
from contextlib import closing
from datetime import timedelta

from eaief.kernel.canonical import canonical_json
from eaief.services.catalog import Binding
from tests.acceptance.test_source_datasets import generate
from tests.catalog.examples import Workshop, builtin_binding, finding, local_source


async def load_metric(world, tmp_path, with_model, *, known=3, missing=False):
    root = tmp_path / "scenario"
    generate(root, 41)
    data = root / "S2"
    with closing(sqlite3.connect(":memory:")) as db:
        for doc in ("entities", "definitions", "observations"):
            db.executescript((data / (doc + ".sql")).read_text(encoding="utf-8"))
        stations = [
            r[0]
            for r in db.execute(
                "SELECT entity_id FROM stations WHERE local_key = 'kiln' ORDER BY entity_id"
            )
        ]
        ((east,),) = db.execute(
            "SELECT entity_id FROM stations WHERE local_key='kiln' AND district='east'"
        )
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
    if missing:
        docs.pop()
    clock(1)
    typed = await w.source(
        {"definitions": docs}, [r[0] for r in rules], "definition", binding=definition
    )
    await w.ingest(typed)
    await w.catalogue.derive(world.request(), typed, definition.type_key)
    model = document = None
    relation = None
    path = None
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
        path.write_text(json.dumps(document), encoding="utf-8")
        model = await local_source(w, local, [*stations, rules[0][0]], ["definition", "neighbour"])
        imported = await w.catalogue.import_semantic_model(world.request(), model, path.name)
        assert imported.unpack() == {"accepted": True, "definitions": 2, "relations": 1}
    source = None
    records = {}
    for n in range(1, known + 1):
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
    world.database.clock.set(tick(known + 1))
    return w, tick, stations, east, relation, path, model, document
