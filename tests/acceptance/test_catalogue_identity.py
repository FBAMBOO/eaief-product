"""Measure every labelled pair across the seeded S2 identity histories through public resolution."""

import json
from datetime import timedelta
from itertools import combinations

import pytest

from tests.acceptance.test_source_datasets import generate
from tests.catalog.examples import Workshop, builtin_binding, install_local_context, witnesses

pytestmark = [
    pytest.mark.acceptance,
    pytest.mark.anyio,
    pytest.mark.ac("AC-03"),
    pytest.mark.case("T-AC03-P"),
]


@pytest.mark.parametrize("with_model", [False, True], ids=["without-model", "local-model"])
@pytest.mark.parametrize("known_range", [(0, 2), (3, 5)])
async def test_every_distinct_pair_and_authoritative_link_through_resolve(
    world, tmp_path, known_range, with_model
):
    folder = tmp_path / "fixture"
    generate(folder, 41)
    data = json.loads((folder / "S2/catalogue-traps.json").read_bytes())
    truth = json.loads((folder / "S2/catalogue-answer-key.json").read_bytes())["identity"]
    w = await Workshop(world).install()
    base = world.database.clock.now()
    if with_model:
        await install_local_context(w, tmp_path, base)

    def tick(n):
        return base + timedelta(seconds=10 * n)

    def before(n):
        world.database.clock.set(tick(n) - timedelta(seconds=1))

    terms = [e["id"] for e in data["entities"]]
    entity = builtin_binding(world.ctx.tenant, "entity")
    edge = builtin_binding(world.ctx.tenant, "equivalence")
    before(1)
    entities = [
        {
            "subjects": [r["id"]],
            "predicate": "entity",
            "conclusion": {k: r[k] for k in ("namespace", "local_key", "display_name")},
            "status": "final",
            "valid_from": tick(0).isoformat(),
        }
        for r in data["entities"]
    ]
    ref = await w.source({"entities": entities}, terms, "entity", binding=entity)
    await w.ingest(ref)
    await w.catalogue.derive(world.request(), ref, entity.type_key)
    sources = {}
    inputs = {}
    authorized = None
    for n in (1, 4):
        before(n)
        decisions = []
        for r in data["equivalences"]:
            if r["recorded_at"] != n:
                continue
            basis = r["basis"]
            group = "rules" if basis == "authoritative_rule" else "others"
            doc = {
                "subjects": [r["left"], r["right"]],
                "predicate": "equivalence",
                "conclusion": "distinct" if basis == "human_distinct" else "same",
                "status": "final",
                "valid_from": tick(r["valid_from"]).isoformat(),
                "valid_until": tick(r["valid_until"]).isoformat()
                if r["valid_until"] is not None
                else None,
            }
            inputs.setdefault(group, {})[r["id"]] = [doc]
            if basis != "authoritative_rule":
                decisions.append(r)
        for group, docs in inputs.items():
            if group not in sources:
                source = await w.source(docs, terms, "equivalence", binding=edge)
                if group == "rules":
                    authorized = await w.catalogue.register_rule(world.request(), source)
            else:
                source = await w.sources.configure(
                    world.request(), sources[group], w.configuration(docs), {}
                )
            sources[group] = source
            await w.ingest(source)
            while await w.catalogue.derive(world.request(), source, edge.type_key):
                pass
        by_locator = {e.locator: ref for e, ref in await witnesses(world)}
        for r in decisions:
            observed = by_locator[r["id"] + ".json#/0"]
            if r["basis"] == "proposal":
                await w.catalogue.propose_equivalence(
                    world.request(), r["left"], r["right"], r["confidence"], observed
                )
            else:
                await w.catalogue.decide_equivalence(
                    world.request(),
                    observed,
                    "same" if r["basis"] == "human_same" else "distinct",
                    tick(r["valid_from"]),
                    tick(r["valid_until"]) if r["valid_until"] else None,
                )
    assert authorized is not None
    world.database.clock.set(tick(6))
    pairs = list(combinations(sorted(terms), 2))
    truth = [sample for sample in truth if known_range[0] <= sample["known_at"] <= known_range[1]]
    queries = tuple(
        (p, "equivalence", tick(sample["as_of"]), tick(sample["known_at"]))
        for sample in truth
        for p in pairs
    )
    answers = await w.catalogue.resolve_history(world.request(), queries)
    distinct = linked = false_merges = hits = 0
    for i, sample in enumerate(truth):
        outcomes = answers[i * len(pairs) : (i + 1) * len(pairs)]
        actual = dict(zip(pairs, outcomes, strict=True))

        merged = {pair for pair, r in actual.items() if r.kind == "fact" and r.value == "same"}
        false_merges += sum(tuple(pair) in merged for pair in sample["distinct"])
        distinct += len(sample["distinct"])
        hits += sum(tuple(pair) in merged for pair in sample["linked"])
        linked += len(sample["linked"])
        for pair in sample["ambiguous"]:
            result = actual[tuple(pair)]
            assert result.kind == "unknown" and result.reason == "ambiguous_subject"
    stations = [e["id"] for e in data["entities"] if e["local_key"] == "kiln"]
    proposals = await w.catalogue.suggest_matches(world.request(), stations[0], tick(2), tick(5))
    proposal = next(p for p in proposals if p.subjects == (stations[0], stations[1]))
    assert proposal.confidence == 1 and len(proposal.witnesses) >= 2
    assert (await w.resolve(tuple(stations), "equivalence", tick(2), tick(5))).kind == "unknown"
    lookup = await w.resolve("kiln", "entity", tick(2), tick(5))
    assert lookup.reason == "ambiguous_subject" and set(lookup.candidates) == {
        e["id"] for e in data["entities"] if e["local_key"] == "kiln"
    }
    assert distinct > 0 and linked > 0
    print(
        f"{world.database.name} false merges {false_merges}/{distinct}, required links {hits}/{linked}, {len(truth) * len(pairs)} pair queries"
    )
    assert (false_merges, hits) == (0, linked)
