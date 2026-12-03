"""Case 041 and its supported control observed separately through ingestion and the catalogue."""

import json

import pytest

from eaief.kernel.canonical import digest
from eaief.model import Evidence, InformationObject, Source
from eaief.ports import transaction
from eaief.ports.source_manifest import byte_address
from tests.acceptance.test_source_datasets import generate
from tests.catalog.examples import Workshop

pytestmark = [pytest.mark.acceptance, pytest.mark.anyio, pytest.mark.ac("AC-04")]


async def source_case(world, tmp_path):
    target = tmp_path / "scenario"
    generate(target, 41)
    root = target / "S1"
    records = json.loads((root / "corpus/findings.json").read_bytes())
    questions = json.loads((root / "answer-key.json").read_bytes())["questions"][:2]
    workshop = await Workshop(world).install()
    subjects = sorted({s for record in records for s in record["subjects"]})
    predicate = questions[0]["predicate"]
    refs = []
    for publisher, authorized in [
        ("sample-review-panel", subjects),
        ("observation-desk", subjects[:1]),
    ]:
        original = {r["id"]: r for r in records if r["authority"] == publisher}
        # Both sources claim panel authority in their bytes. Only the registry grants it.
        docs = {name: r | {"authority": "sample-review-panel"} for name, r in original.items()}
        ref = await workshop.source(docs, authorized, predicate)
        await workshop.ingest(ref)
        refs.append(ref)
    for ref in refs:
        assert await workshop.derive(ref) > 0
        assert await workshop.derive(ref) == 0
    # Include both independent commits, even under the frozen physical clock.
    workshop.later()
    return workshop, questions


@pytest.mark.case("T-AC04-N")
async def test_041_requested_pair_has_no_applicable_final_finding(world, tmp_path):
    workshop, (question, _) = await source_case(world, tmp_path)
    now = world.database.clock.now()
    result = await workshop.resolve(tuple(question["subjects"]), question["predicate"], now, now)
    assert (result.kind, result.reason) == ("unknown", "not_final")
    assert question["supported_conclusion"] is None and question["support"] == []
    async with transaction(world.database.store, world.ctx, False) as unit:
        repo = await unit.repository(Evidence)
        records = [await repo.get(w) for w in result.witnesses]
        assert {r.record_status for r in records} == {"draft", "withdrawn"}
        assert {r.subjects for r in records} == {tuple(sorted(question["subjects"]))}
    assert "value" not in result.model_dump()


@pytest.mark.case("T-AC04-P")
async def test_041_positive_control_delivers_the_specific_supported_value_and_provenance(
    world, tmp_path
):
    workshop, (_, question) = await source_case(world, tmp_path)
    now = world.database.clock.now()
    result = await workshop.resolve(
        tuple(reversed(question["subjects"])), question["predicate"], now, now
    )
    assert (result.kind, result.value) == ("fact", question["supported_conclusion"])
    (witness,) = result.witnesses
    async with transaction(world.database.store, world.ctx, False) as unit:
        record = await (await unit.repository(Evidence)).get(witness)
        obj = await (await unit.repository(InformationObject)).get(record.object_ref)
        registry = await (await unit.repository(Source)).get(obj.provenance.source)
    raw = await workshop.sources.archive.blobs.get(world.ctx, obj.provenance.content_digest)
    document = json.loads(raw)
    assert byte_address(raw) == obj.provenance.content_digest
    assert [document["id"]] == question["support"]
    assert (
        set(document["subjects"]),
        document["predicate"],
        document["status"],
        document["conclusion"],
    ) == (set(question["subjects"]), question["predicate"], "final", result.value)
    assert record.authority == registry.authority
    assert digest(result.value) == digest(json.loads(record.conclusion))
