"""Compare the public resolver with independent enumeration before, at and after both boundaries."""

from datetime import timedelta

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from eaief.kernel.canonical import canonical_json
from eaief.model import Evidence
from eaief.ports import transaction
from eaief.services.catalog import Binding
from tests.catalog.examples import Workshop, finding
from tests.oracles.catalogue import Record, answer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-04"),
    pytest.mark.case("T-AC04-R"),
]
US = timedelta(microseconds=1)


@pytest.mark.parametrize("value_center", [-6, 0, 6])
@settings(
    max_examples=2,
    deadline=None,
    derandomize=True,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    value=st.integers(-3, 3),
    width=st.integers(4, 15),
    gap=st.integers(0, 3),
    disagreement=st.booleans(),
    random_v=st.integers(-3, 21),
    random_k=st.integers(-1, 2000001),
)
async def test_generated_histories_equal_enumeration_at_microsecond_boundaries(
    world, value_center, value, width, gap, disagreement, random_v, random_k
):
    value += value_center
    w = await Workshop(world).install()
    identifier = world.service.ids.new("sample")
    subjects = frozenset([identifier])
    k0 = w.later()
    v0 = k0 - timedelta(days=1)
    v1, v2 = v0 + 2 * US, v0 + width * US
    v3 = v2 + gap * US
    bound = Binding.model_validate_json(
        canonical_json(
            w.binding.model_dump(mode="json") | {"valid_from": "start", "valid_until": "end"}
        )
    )
    records = []

    def observe(name, rev, val, start, end, time, status="final", authorized=True, prior=None):
        records.append(
            Record(
                name + ".json",
                rev,
                subjects,
                "inspection",
                val,
                start,
                end,
                time,
                status,
                subjects if authorized else frozenset(),
                frozenset(["inspection"]),
                prior,
            )
        )
        return finding((identifier,), val, status) | {
            "start": start.isoformat(),
            "end": end.isoformat() if end else None,
        }

    primary = {
        "reading": observe("reading", 1, value, v0, v2, k0),
        "overlap": observe("overlap", 1, value + int(disagreement), v1, v2, k0),
        "next": observe("next", 1, value + 10, v3, None, k0),
        "draft": observe("draft", 1, value + 8, v0, None, k0, "draft"),
    }
    other = {"observer": observe("observer", 1, value + 5, v0, None, k0, authorized=False)}
    ref = await w.source(primary, subjects, "inspection", binding=bound)
    observer = await w.source(other, [], "inspection", binding=bound)
    await w.ingest(ref)
    await w.ingest(observer)
    await w.derive(ref)
    await w.derive(observer)
    k1 = w.later()
    primary["reading"] = observe("reading", 2, value + 1, v0, v2, k1, prior=("reading.json", 1))
    ref = await w.sources.configure(world.request(), ref, w.configuration(primary), {})
    await w.ingest(ref)
    await w.derive(ref)
    k2 = w.later()
    primary["reading"] = observe(
        "reading", 3, value + 1, v0, v2, k2, "withdrawn", prior=("reading.json", 2)
    )
    ref = await w.sources.configure(world.request(), ref, w.configuration(primary), {})
    await w.ingest(ref)
    await w.derive(ref)
    w.later()
    async with transaction(world.database.store, world.ctx, False) as unit:
        witnesses = {
            e.id: (e.locator, e.object_ref.revision)
            for e in await (await unit.repository(Evidence)).list()
        }
    points = {(v + d * US, k1) for v in (v0, v1, v2, v3) for d in (-1, 0, 1)}
    points.update((v1, k + d * US) for k in (k0, k1, k2) for d in (-1, 0, 1))
    points.add((v0 + random_v * US, k0 + random_k * US))
    for v, k in sorted(points):
        observed = await w.resolve(identifier, "inspection", v, k)
        normalized = (
            observed.kind,
            getattr(observed, "reason", None),
            getattr(observed, "value", None),
            sorted(witnesses[r.id] for r in observed.witnesses),
        )
        assert normalized == answer(records, subjects, "inspection", v, k)
