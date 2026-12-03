"""Case 041 through stored governed retrieval: unsupported material and a supported control."""

import pytest

from eaief.kernel.refs import Ref
from eaief.model import Evidence, JsonObject, RetrievalPlan, Source
from eaief.ports import transaction
from eaief.services.retrieval import GovernedIndex
from eaief.services.retrieval.plans import Retrieval
from eaief.services.sources.registry import source_ref
from tests.acceptance.test_catalogue_findings import source_case
from tests.retrieval.examples import identifier

pytestmark = [pytest.mark.anyio, pytest.mark.acceptance, pytest.mark.ac("WP07-A6")]


def plan_for(
    world, sources, query, methods=("catalogue",), *, deadline_seconds=10, filters=(), **options
):
    at = world.database.clock.now()
    return RetrievalPlan(
        tenant=world.ctx.tenant,
        id=world.service.ids.new("rtp"),
        revision=1,
        created_at=at,
        created_by=world.ctx.principal,
        as_of=at,
        task=Ref("task", identifier("tsk", 1), 1, world.ctx.tenant),
        budget=Ref("other_registered", identifier("bdg", 1), 1, world.ctx.tenant),
        sources=sources,
        methods=methods,
        query=query,
        filters=filters,
        stop_conditions=("limit",),
        deadline_seconds=deadline_seconds,
        **options,
    )


async def sources(world):
    async with transaction(world.database.store, world.ctx, False) as unit:
        return tuple(source_ref(r) for r in await (await unit.repository(Source)).list())


@pytest.mark.ac("WP07-A7")
@pytest.mark.case("T-WP07-041-N")
async def test_041_retrieval_preserves_unknown_and_labels_document_authority(world, tmp_path):
    workshop, (question, _) = await source_case(world, tmp_path)
    at = world.database.clock.now()
    declared = await sources(world)
    index = GovernedIndex(world.service)
    retrieval = Retrieval(index)
    args = {
        "subjects": question["subjects"],
        "predicate": question["predicate"],
        "known_at": at.isoformat(),
    }
    raw = await workshop.resolve(tuple(question["subjects"]), question["predicate"], at, at)
    (result,) = await retrieval.execute(
        world.ctx, plan_for(world, declared, "inspection", catalogue_query=JsonObject(args))
    )
    released = result.method_details.unpack()["resolution"]
    assert raw.kind == "unknown" and raw.reason == "not_final"
    assert released == raw.model_dump(mode="json") and "value" not in released
    assert result.evidence == raw.witnesses and not question["support"]
    await index.consume(world.request())
    documents = await retrieval.execute(
        world.ctx,
        plan_for(
            world, declared, "draft withdrawn final", ("lexical",), limit=30, per_source_limit=30
        ),
    )
    labelled = [d for d in documents if d.object_ref is not None]
    assert {"draft", "withdrawn", "final"} <= {
        d.method_details.unpack()["record_status"] for d in labelled
    }
    assert any(
        not set(question["subjects"])
        <= set(d.method_details.unpack()["registered_authority"]["subjects"])
        for d in labelled
    )
    assert all(
        d.evidence == () and not d.method_details.unpack().get("resolution") for d in labelled
    )
    citation = await retrieval.read_result(
        world.ctx, Ref("other_registered", result.id, 1, world.ctx.tenant), as_of=at
    )
    assert citation.method_details.unpack()["resolution"] == released


@pytest.mark.ac("WP07-A7")
@pytest.mark.case("T-WP07-041-P")
async def test_041_retrieval_delivers_the_supported_fact_and_existing_witness(world, tmp_path):
    workshop, (_, question) = await source_case(world, tmp_path)
    at = world.database.clock.now()
    requested = plan_for(
        world,
        await sources(world),
        "inspection",
        catalogue_query=JsonObject(
            {
                "subjects": list(reversed(question["subjects"])),
                "predicate": question["predicate"],
                "known_at": at.isoformat(),
            }
        ),
    )
    raw = await workshop.resolve(tuple(question["subjects"]), question["predicate"], at, at)
    (result,) = await Retrieval(GovernedIndex(world.service)).execute(world.ctx, requested)
    delivered = result.method_details.unpack()["resolution"]
    assert delivered == raw.model_dump(mode="json") and delivered["kind"] == "fact"
    assert result.outcome == "found" and delivered["value"] == question["supported_conclusion"]
    assert result.evidence == raw.witnesses and len(result.evidence) == 1
    async with transaction(world.database.store, world.ctx, False) as unit:
        witness = await (await unit.repository(Evidence)).get(result.evidence[0])
        assert witness.record_status == "final" and set(witness.subjects) == set(
            question["subjects"]
        )
        assert set(witness.subjects) <= set(witness.authority.subjects)


@pytest.mark.case("T-WP07-REL-P")
async def test_relation_plan_ignores_proposals_and_returns_witnessed_authoritative_path(world):
    from eaief.kernel.errors import InvalidValue
    from tests.catalog.examples import Workshop, builtin_binding, witnesses

    w = await Workshop(world).install()
    at = world.database.clock.now()
    link = builtin_binding(world.ctx.tenant, "equivalence")
    document = {
        "subjects": ["pump-code", "pump-label"],
        "predicate": "equivalence",
        "conclusion": "same",
        "status": "final",
        "valid_from": at.isoformat(),
    }
    source = await w.source(
        {"named": [document]}, document["subjects"], "equivalence", binding=link
    )
    await w.ingest(source)
    assert await w.catalogue.derive(world.request(), source, link.type_key)
    (witness,) = [ref for e, ref in await witnesses(world) if e.locator == "named.json#/0"]
    await w.catalogue.propose_equivalence(world.request(), "pump-code", "pump-label", 1.0, witness)
    service = Retrieval(GovernedIndex(world.service), max_expansion_depth=2)

    def request(depth):
        return plan_for(
            world,
            (source,),
            "equivalence",
            ("relation",),
            expansion_depth=depth,
            catalogue_query=JsonObject(
                {
                    "subjects": ["pump-code"],
                    "predicate": "equivalence",
                    "known_at": w.later().isoformat(),
                }
            ),
        )

    with pytest.raises(InvalidValue):
        await service.execute(world.ctx, request(3))
    (absent,) = await service.execute(world.ctx, request(1))
    assert absent.outcome == "empty" and absent.evidence == ()
    await w.catalogue.decide_equivalence(world.request(), witness, "same", at)
    (present,) = await service.execute(world.ctx, request(1))
    assert present.outcome == "found" and witness in present.evidence
    detail = present.method_details.unpack()
    assert len(detail["relation_path"]) == 1 and detail["target"] == "pump-label"
    saved = await service.read_result(
        world.ctx,
        Ref("other_registered", present.id, 1, world.ctx.tenant),
        as_of=world.database.clock.now(),
    )
    assert saved.evidence == present.evidence and saved.method_details == present.method_details
    (zero,) = await service.execute(world.ctx, request(0))
    assert zero.outcome == "empty" and zero.evidence == ()


@pytest.mark.case("T-WP07-FEDERATED")
async def test_one_plan_carries_live_fusion_catalogue_and_authoritative_relation_outcomes(world):
    from eaief.adapters.index.embedding import DeterministicEmbedder
    from tests.catalog.examples import Workshop, finding
    from tests.contract.test_retrieval_vectors import capability

    w = await Workshop(world).install()
    source = await w.source({"inspection": finding()}, ["kiln"], "inspection")
    await w.ingest(source)
    assert await w.derive(source) > 0
    known = w.later()
    direct = await w.resolve("kiln", "inspection", known, known)
    assert direct.kind == "fact" and direct.value == "sealed"
    index = GovernedIndex(world.service, embedder=DeterministicEmbedder("workshop", 16))
    await index.consume(world.request())
    service = Retrieval(index, sources=w.sources, max_expansion_depth=1)
    plan = plan_for(
        world,
        (source,),
        "inspection",
        ("live", "lexical", "vector", "catalogue", "relation"),
        limit=24,
        per_source_limit=24,
        expansion_depth=1,
        catalogue_query=JsonObject(
            {
                "subjects": ["kiln"],
                "predicate": "inspection",
                "known_at": world.database.clock.now().isoformat(),
            }
        ),
    )
    rows = await service.execute(world.ctx, plan)
    groups = {r.method: r for r in rows}
    assert list(groups) == ["live", "fused", "catalogue", "relation"]
    assert groups["live"].outcome == "found" and groups["live"].evidence == ()
    assert groups["fused"].outcome == (
        "found" if await capability(world.database, world.ctx) else "unavailable"
    )
    assert groups["catalogue"].method_details.unpack()["resolution"]["value"] == "sealed"
    assert groups["relation"].outcome == "empty"
    assert len({r.access_decision for r in rows}) == 1
    assert all(r.source == source and r.plan.id == plan.id for r in rows)


@pytest.mark.ac("WP07-A7")
@pytest.mark.case("T-WP07-CATALOGUE-CONFLICT")
async def test_catalogue_plan_and_reread_retain_the_open_conflict_and_every_witness(world):
    from eaief.model import Conflict
    from tests.catalog.examples import Workshop, finding

    w = await Workshop(world).install()
    source = await w.source(
        {"east": finding(value="sealed"), "west": finding(value="open")}, ["kiln"], "inspection"
    )
    await w.ingest(source)
    assert await w.derive(source) > 0
    at = w.later()
    direct = await w.resolve("kiln", "inspection", at, at)
    assert direct.kind == "conflict" and direct.conflict is not None and len(direct.witnesses) == 2
    retrieval = Retrieval(GovernedIndex(world.service), sources=w.sources)
    plan = plan_for(
        world,
        (source,),
        "inspection",
        catalogue_query=JsonObject(
            {"subjects": ["kiln"], "predicate": "inspection", "known_at": at.isoformat()}
        ),
    )
    (record,) = await retrieval.execute(world.ctx, plan)
    assert record.outcome == "found" and record.evidence == direct.witnesses
    assert record.method_details.unpack()["resolution"] == direct.model_dump(mode="json")
    async with transaction(world.database.store, world.ctx, False) as unit:
        raw = await (await unit.repository(Conflict)).get(direct.conflict)
        assert raw.status == "open" and set(raw.witnesses) == set(record.evidence)
    reread = await retrieval.read_result(
        world.ctx, Ref("other_registered", record.id, 1, world.ctx.tenant), as_of=at
    )
    assert reread.method_details == record.method_details and reread.evidence == direct.witnesses
