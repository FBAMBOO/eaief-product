"""Batch independently drawn histories through real ingestion, notice transactions and public reads."""

import hashlib
import json
import os
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
from functools import partial
from pathlib import Path
from random import Random

import anyio
import pytest
from anyio.from_thread import BlockingPortal
from hypothesis import HealthCheck, Phase, find, given, seed, settings, statistics
from hypothesis import strategies as st

from eaief.kernel.canonical import canonical_json
from eaief.model import JsonObject
from eaief.services.admin import generate_key
from eaief.services.catalog import Binding
from tests.catalog.examples import Workshop, builtin_binding, finding, witnesses
from tests.oracles.catalogue_histories import Link, Reading, enumerate_answer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-04"),
    pytest.mark.case("T-AC04-R"),
]
US = timedelta(microseconds=1)
SECOND = 1_000_000
BATCH = int(os.environ.get("EAIEF_CATALOGUE_BATCH", "2"))
SHARDS = int(os.environ.get("EAIEF_CATALOGUE_SHARDS", "50"))
SEED = int(os.environ.get("EAIEF_CATALOGUE_SEED", "170038"))
FIRST_SHARD = int(os.environ.get("EAIEF_CATALOGUE_FIRST_SHARD", "0"))
# Together these seeded draws include adjacent and gapped periods, agreement and disagreement,
# and alias changes before, at and after a reading's validity end.
DEFAULT_SHARDS = (0, 2, 3, 5, 7)


@dataclass(frozen=True)
class Example:
    value: int
    start: int
    width: int
    gap: int
    correction: int
    different: bool
    switch: int
    random_valid: int
    random_known: int


def histories_for(shard):
    return st.builds(
        Example,
        st.integers(shard * 200_001 - 100_000, shard * 200_001 + 100_000),
        st.integers(-2, 0),
        st.integers(4, 7),
        st.integers(0, 3),
        st.integers(1, 15),
        st.booleans(),
        st.integers(2, 5),
        st.integers(-8, 14),
        st.integers(0, 5 * SECOND),
    )


def add_reading(
    readings, predicate, valid, group, name, rev, sub, value, status, start, end, k, scoped=True
):
    locator = f"{name}.json#/{len(group)}"
    readings.append(
        Reading(
            locator,
            rev,
            sub,
            predicate,
            value,
            status,
            start,
            end,
            k,
            scoped,
            (locator, rev - 1) if rev > 1 else None,
        )
    )
    group.append(
        finding((sub,), value, status)
        | {
            "predicate": predicate,
            "start": valid(start).isoformat(),
            "end": valid(end).isoformat() if end is not None else None,
        }
    )


def exercise_examples(shard, strategy, callback, *, report_statistics=False):
    @seed(SEED + shard)
    @settings(
        max_examples=BATCH,
        database=None,
        deadline=None,
        phases=(Phase.generate, Phase.shrink),
        suppress_health_check=[HealthCheck.too_slow],
    )
    @given(example=strategy)
    def property_test(example):
        callback(example)

    if report_statistics and os.environ.get("EAIEF_CATALOGUE_STATISTICS"):
        with statistics.collector.with_value(
            lambda stats: print(statistics.describe_statistics(stats))
        ):
            property_test()
    else:
        property_test()


async def isolated_world(world):
    ids = world.service.ids
    ctx = replace(
        world.ctx,
        tenant=ids.new("ten"),
        principal=ids.new("pri"),
        request_id=ids.new("req"),
        trace_id=ids.new("trc"),
    )
    initial = await world.identity.bootstrap(
        ctx, "Reference workshop", "Curator", registration=generate_key().registration
    )
    return replace(world, ctx=ctx, tenant=initial.tenant, admin=initial.principal, key=initial.key)


@pytest.mark.parametrize(
    "shard",
    [
        *DEFAULT_SHARDS,
        *(
            pytest.param(shard, marks=pytest.mark.proof, id=f"proof-{shard}")
            for shard in range(FIRST_SHARD, FIRST_SHARD + SHARDS)
        ),
    ],
)
async def test_generated_source_histories_match_independent_enumeration(world, shard):
    samples = []
    exercise_examples(shard, histories_for(shard), samples.append)
    assert len(samples) == len(set(samples)) == BATCH
    record = os.environ.get("EAIEF_CATALOGUE_EVIDENCE")
    output = Path(record) if record else None
    label = f"{world.database.name}-{shard:04d}.json"
    if output:
        (output / "raw").mkdir(parents=True, exist_ok=True)
        (output / "raw" / label).write_text(
            json.dumps(
                {"seed": SEED + shard, "histories": [asdict(x) for x in samples]}, sort_keys=True
            ),
            encoding="utf-8",
        )
    checks, proof = await observe(world, shard, samples)
    # Stage the independently drawn histories together so their source and policy setup can be shared.
    # Account for each observed history exactly once in the reported Hypothesis statistics.
    verified = set()

    def verify(sample):
        for coordinates, actual, expected in checks[sample]:
            assert actual == expected, (shard, sample, coordinates, actual, expected)
        verified.add(sample)

    failing = next((s for s in samples if any(a != b for _, a, b in checks[s])), None)
    if failing is not None:
        index = samples.index(failing)

        async def replay(candidate):
            batch = samples.copy()
            batch[index] = candidate
            results, _ = await observe(await isolated_world(world), shard, batch)
            return any(actual != expected for _, actual, expected in results[candidate])

        async with BlockingPortal() as portal:

            def shrink():
                return find(
                    st.one_of(histories_for(shard), st.just(failing)),
                    lambda s: portal.call(replay, s),
                    random=Random(SEED + shard),
                    settings=settings(deadline=None, database=None, max_examples=150),
                )

            minimal = await anyio.to_thread.run_sync(shrink)
        if output:
            (output / "raw" / ("shrunk-" + label)).write_text(
                json.dumps(asdict(minimal)), encoding="utf-8"
            )
        pytest.fail(
            f"Generated history disagrees with the oracle; seed {SEED + shard}, minimized history {minimal!r}"
        )
    exercise_examples(shard, st.sampled_from(samples), verify, report_statistics=True)
    assert verified == set(samples)
    if output:
        (output / "delivered").mkdir(parents=True, exist_ok=True)
        (output / "delivered" / label).write_text(json.dumps(proof), encoding="utf-8")
    print(
        f"{world.database.name} shard {shard} seed {SEED + shard}: {len(samples)} histories, {proof['comparisons']} comparisons"
    )


async def test_stored_catalogue_histories_match_on_each_store(world, request):
    archive = Path(__file__).resolve().parents[1] / "catalog" / "wp06-replay.json"
    raw = archive.read_bytes()
    assert (
        hashlib.sha256(raw).hexdigest()
        == "4f11f1f9de86881e053db5283538db3cf2e4e97c15ac11b16fa28e41868707ae"
    )
    recorded = json.loads(raw)
    samples = [Example(**row) for row in recorded["histories"]]
    checks, proof = await observe(world, recorded["shard"], samples)
    assert proof["comparisons"] == sum(len(items) for items in checks.values())
    assert all(observed == expected for items in checks.values() for _, observed, expected in items)
    assert proof["comparisons"] == 102
    assert (
        proof["returned_sha256"]
        == proof["oracle_sha256"]
        == ("e846ef9ad09f0966bbac664e611c44e603bb51b5cc245137b9d33e0d35b2a7a7")
    )
    request.node.user_properties.extend(
        [
            ("stored_catalogue_histories", len(samples)),
            ("stored_catalogue_comparisons", proof["comparisons"]),
            ("stored_catalogue_oracle_digest", proof["oracle_sha256"]),
        ]
    )


async def observe(world, shard, samples):
    checks = defaultdict(list)
    delivered_digest = hashlib.sha256()
    expected_digest = hashlib.sha256()
    w = await Workshop(world).install()
    base = world.database.clock.now()
    vbase = base - timedelta(days=1)

    def valid(n):
        return vbase + n * US

    def known(n):
        return base + n * US

    def advance(n):
        world.database.clock.set(known(n))

    bound = Binding.model_validate_json(
        canonical_json(
            w.binding.model_dump(mode="json")
            | {"input": "json_array", "valid_from": "start", "valid_until": "end"}
        )
    )
    eq = builtin_binding(world.ctx.tenant, "equivalence")
    primary, other, observers, edges = [], [], [], []
    corrections, retractions = [], []
    histories = []
    predicates = []
    subjects = []
    for i, s in enumerate(samples):
        uid = f"{shard}-{i}"
        a, b, alias = ("press-" + uid, "oven-" + uid, "unit-" + uid)
        predicate = "reading-" + uid
        predicates.append(predicate)
        subjects.extend((a, b, alias))
        readings = []
        links = []

        row = partial(add_reading, readings, predicate, valid)

        end = s.start + s.width
        # The later effective period already exists when the old period is corrected and withdrawn.
        row(primary, "main", 1, a, s.value, "final", s.start, end, SECOND)
        row(other, "others", 1, a, s.value + int(s.different), "final", s.start + 2, end, SECOND)
        row(other, "others", 1, a, s.value + 12, "final", end + s.gap, None, SECOND)
        row(other, "others", 1, a, s.value + 2, "draft", s.start - 1, None, SECOND)
        row(other, "others", 1, b, s.value - 7, "final", s.start, None, SECOND)
        row(
            observers, "observer", 1, a, s.value + 23, "final", s.start - 3, None, SECOND + 1, False
        )
        row(corrections, "main", 2, a, s.value + s.correction, "final", s.start, end, 3 * SECOND)
        row(
            retractions, "main", 3, a, s.value + s.correction, "withdrawn", s.start, end, 4 * SECOND
        )
        for name, begin, until in ((a, s.start, s.switch), (b, s.switch, None)):
            links.append(Link(alias, name, begin, until, 2 * SECOND, f"links.json#/{len(edges)}"))
            edges.append(
                {
                    "subjects": [alias, name],
                    "predicate": "equivalence",
                    "status": "final",
                    "conclusion": "same",
                    "valid_from": valid(begin).isoformat(),
                    "valid_until": valid(until).isoformat() if until is not None else None,
                }
            )
        histories.append((s, a, alias, predicate, readings, links))
    source = await w.source({"main": primary, "others": other}, subjects, predicates, binding=bound)
    observer = await w.source({"observer": observers}, [], predicates, binding=bound)
    linker = await w.source({"links": edges}, subjects, "equivalence", binding=eq)
    await w.catalogue.register_rule(world.request(), linker)
    for ref in (source, observer, linker):
        await w.ingest(ref)
    advance(SECOND)
    await w.derive(source)
    await w.derive(observer)
    advance(2 * SECOND)
    await w.catalogue.derive(world.request(), linker, eq.type_key)
    for step, rows in [(3, corrections), (4, retractions)]:
        advance(step * SECOND)
        source = await w.sources.configure(
            world.request(), source, w.configuration({"main": rows, "others": other}), {}
        )
        await w.ingest(source)
        await w.derive(source)
    refs = {ref.id: (e.locator, e.object_ref.revision) for e, ref in await witnesses(world)}

    async def check(points, held=()):
        cases = [(v, k, sub, h) for (v, k), group in sorted(points.items()) for sub, h in group]
        for offset in range(0, len(cases), 1024):
            batch = cases[offset : offset + 1024]
            queries = tuple((sub, h[3], valid(v), known(k)) for v, k, sub, h in batch)
            outcomes = await w.catalogue.resolve_history(world.request(), queries)
            for result, (v, k, sub, h) in zip(outcomes, batch, strict=True):
                observed = (
                    result.kind,
                    getattr(result, "reason", None),
                    getattr(result, "value", None),
                    sorted(refs[r.id] for r in result.witnesses),
                )
                expected = enumerate_answer(h[4], h[5], sub, h[3], v, k, held)
                delivered_digest.update(json.dumps([sub, v, k, sorted(held), observed]).encode())
                expected_digest.update(json.dumps([sub, v, k, sorted(held), expected]).encode())
                checks[h[0]].append(((sub, v, k, tuple(sorted(held))), observed, expected))
        return len(cases)

    advance(5 * SECOND)
    hold = defaultdict(list)
    for h in histories:
        hold[(h[0].start, SECOND)].append((h[1], h))
    conf = w.configuration({"main": retractions, "others": other}).unpack()
    conf["records"]["main.json"] = "{broken"
    source = await w.sources.configure(world.request(), source, JsonObject(conf), {})
    await w.ingest(source)
    await w.derive(source)
    await check(hold, {"main.json"})
    advance(6 * SECOND)
    source = await w.sources.configure(
        world.request(), source, w.configuration({"main": retractions, "others": other}), {}
    )
    await w.ingest(source)
    await w.derive(source)
    await check(hold)
    points = defaultdict(list)
    for h in histories:
        sample, a, alias, predicate, reads, links = h
        boundaries = {n for row in [*reads, *links] for n in (row.start, row.end) if n is not None}
        coords = {(v + d, 3 * SECOND) for v in boundaries for d in (-1, 0, 1)}
        coords.update(
            (sample.start + 2, k + d)
            for k in {r.recorded for r in [*reads, *links]}
            for d in (-1, 0, 1)
        )
        coords.add((sample.random_valid, sample.random_known))
        for v, k in coords:
            for sub in (a, alias):
                points[v, k].append((sub, h))
    n = await check(points)
    return checks, {
        "seed": SEED + shard,
        "histories": len(histories),
        "comparisons": n + 2 * len(histories),
        "returned_sha256": delivered_digest.hexdigest(),
        "oracle_sha256": expected_digest.hexdigest(),
    }
