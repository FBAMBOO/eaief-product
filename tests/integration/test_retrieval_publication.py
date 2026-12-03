"""Publication interleavings with independent requests in one synthetic tenant."""

import json
from time import monotonic

import anyio
import pytest

from eaief.kernel.refs import Ref
from eaief.model import RetrievalPlan, RetrievalResult
from eaief.ports import transaction
from eaief.services.registry.catalog import tenant_ref
from eaief.services.retrieval import GovernedIndex
from eaief.services.retrieval.execution import Execution
from eaief.services.retrieval.plans import Retrieval
from tests.acceptance.test_retrieval_findings import plan_for
from tests.retrieval.examples import identifier, store_documents, workshop

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP07-A6"),
    pytest.mark.case("retrieval-publication"),
]


async def collection(database):
    world = await workshop(database, 1)
    index = GovernedIndex(world.service)
    (entry,) = await store_documents(world, [{"id": 1, "text": "Amber ledger."}])
    await index.upsert(world.ctx, (entry,))
    source = Ref("source", identifier("src", 1), 1, world.ctx.tenant)
    return world, Retrieval(index), entry, source


def record(request, rows):
    request.node.user_properties.append(("publication", json.dumps(rows, sort_keys=True)))


async def test_eight_plans_publish_their_first_observation(database, monkeypatch, request):
    world, retrieval, entry, source = await collection(database)
    plans = [plan_for(world, (source,), "amber", ("lexical",)) for _ in range(8)]
    observations = {p.id: [] for p in plans}
    elapsed = {}
    delivered = {}
    ready = anyio.Event()
    prepare = Execution.prepare

    async def observe(run, decision):
        await prepare(run, decision)
        rows = observations[run.plan.id]
        rows.append([r.outcome for r in run.delivered])
        if len(rows) == 1:
            if all(observations.values()):
                ready.set()
            await ready.wait()

    async def execute(plan):
        start = monotonic()
        delivered[plan.id] = await retrieval.execute(world.request(), plan)
        elapsed[plan.id] = monotonic() - start

    monkeypatch.setattr(Execution, "prepare", observe)
    async with anyio.create_task_group() as group:
        for plan in plans:
            group.start_soon(execute, plan)
    record(
        request,
        [
            {
                "plan": n + 1,
                "prepared": observations[p.id],
                "elapsed_s": elapsed[p.id],
                "delivered": [r.outcome for r in delivered[p.id]],
            }
            for n, p in enumerate(plans)
        ],
    )
    assert all([r.object_ref for r in rows] == [entry.revision_ref] for rows in delivered.values())
    assert all(len(rows) == 1 for rows in observations.values())
    async with transaction(database.store, world.ctx, False) as unit:
        assert await (await unit.repository(RetrievalPlan)).count() == len(plans)
        assert await (await unit.repository(RetrievalResult)).count() == len(plans)


async def test_ordinary_decisions_between_read_and_publish_preserve_the_hit(
    database, monkeypatch, request
):
    world, retrieval, entry, source = await collection(database)
    plan = plan_for(world, (source,), "amber", ("lexical",), deadline_seconds=3)
    prepare = Execution.prepare
    observations = []
    decisions = []
    send, receive = anyio.create_memory_object_stream[anyio.Event](0)

    async def observe(run, decision):
        await prepare(run, decision)
        observations.append([r.outcome for r in run.delivered])
        if any(r.outcome == "found" for r in run.delivered):
            committed = anyio.Event()
            await send.send(committed)
            await committed.wait()

    async def ordinary_reader():
        async with receive:
            async for committed in receive:
                result = await world.service.enforce(
                    world.request(), "retrieval.query", tenant_ref(world.ctx.tenant)
                )
                decisions.append(result.effect)
                committed.set()

    monkeypatch.setattr(Execution, "prepare", observe)
    start = monotonic()
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(ordinary_reader)
        async with send:
            results = await retrieval.execute(world.request(), plan)
    record(
        request,
        {
            "prepared": observations,
            "ordinary_decisions": len(decisions),
            "elapsed_s": monotonic() - start,
            "delivered": [r.outcome for r in results],
        },
    )
    assert decisions and all(effect != "deny" for effect in decisions)
    assert [r.object_ref for r in results] == [entry.revision_ref]
    assert observations == [["found"]]


def after_ranking(monkeypatch, mutate):
    prepare = Execution.prepare
    observations = []

    async def interleave(run, decision):
        await prepare(run, decision)
        observations.append(tuple(run.delivered))
        await mutate(len(observations))

    monkeypatch.setattr(Execution, "prepare", interleave)
    return observations


@pytest.mark.parametrize(
    ("change", "fields"),
    [
        ("withdrawn", {"deleted": True}),
        ("hidden", {"withheld": True}),
        ("reader_removed", {"acl": ["closed"]}),
        ("classification_raised", {"classification": "restricted"}),
        ("projection_deleted", None),
    ],
    ids=["withdrawn", "hidden", "acl", "classification", "projection"],
)
async def test_changed_hit_is_withheld_and_unchanged_sibling_publishes(
    database, monkeypatch, request, change, fields
):
    world, retrieval, entry, source = await collection(database)
    (sibling,) = await store_documents(world, [{"id": 2, "text": "Amber ledger."}])
    await retrieval.index.upsert(world.ctx, (sibling,))

    async def mutate(n):
        if n == 1:
            if fields is None:
                await retrieval.index.delete(world.request(), (entry.revision_ref,))
            else:
                await store_documents(
                    world, [{"id": 1, "revision": 2, "text": entry.text} | fields]
                )

    observations = after_ranking(monkeypatch, mutate)
    plan = plan_for(world, (source,), "amber", ("lexical",), history=True)
    actual = await retrieval.execute(world.request(), plan)
    raw = [[r.object_ref.id for r in rows] for rows in observations]
    delivered = [r.object_ref.id for r in actual]
    record(request, {"change": change, "raw": raw, "published": delivered})
    assert raw == [[entry.revision_ref.id, sibling.revision_ref.id], [sibling.revision_ref.id]]
    assert delivered == [sibling.revision_ref.id]
    async with transaction(database.store, world.ctx, False) as unit:
        assert tuple(await (await unit.repository(RetrievalResult)).list()) == actual


async def test_changed_policy_denies_prepared_result(database, monkeypatch, request):
    from eaief.kernel.errors import PolicyDenied

    world, retrieval, entry, source = await collection(database)
    plan = plan_for(world, (source,), "amber", ("lexical",))

    async def revoke(n):
        assert n == 1
        await world.install()

    observations = after_ranking(monkeypatch, revoke)
    with pytest.raises(PolicyDenied) as refused:
        await retrieval.execute(world.request(), plan)
    assert [[r.object_ref for r in rows] for rows in observations] == [[entry.revision_ref]]
    decision, audit, _ = await world.evidence(refused.value.decision)
    assert decision.effect == "deny" and audit.decision.id == decision.id
    async with transaction(database.store, world.ctx, False) as unit:
        assert await (await unit.repository(RetrievalPlan)).count() == 0
        assert await (await unit.repository(RetrievalResult)).count() == 0
    record(request, {"raw": ["found"], "published": [], "decision": decision.effect})


async def test_two_changed_observations_store_one_unavailable_receipt(
    database, monkeypatch, request
):
    world, retrieval, entry, source = await collection(database)
    others = await store_documents(world, [{"id": i, "text": entry.text} for i in (2, 3)])
    await retrieval.index.upsert(world.ctx, others)
    changes = (entry, others[0])

    async def remove_one(n):
        await retrieval.index.delete(world.request(), (changes[n - 1].revision_ref,))

    observations = after_ranking(monkeypatch, remove_one)
    (receipt,) = await retrieval.execute(
        world.request(), plan_for(world, (source,), "amber", ("lexical",))
    )
    raw = [[r.object_ref.id for r in rows] for rows in observations]
    record(request, {"raw": raw, "delivered": [receipt.outcome], "returned": receipt.returned})
    assert raw == [
        [e.revision_ref.id for e in (entry, *others)],
        [e.revision_ref.id for e in others],
    ]
    assert receipt.outcome == "unavailable" and receipt.returned == 0
    assert receipt.object_ref is receipt.locator is receipt.score is receipt.method_details is None
    assert receipt.method_scores == receipt.evidence == receipt.standing == ()
    async with transaction(database.store, world.ctx, False) as unit:
        assert list(await (await unit.repository(RetrievalResult)).list()) == [receipt]
    decision, audit, _ = await world.evidence(receipt.access_decision.id)
    assert decision.effect == "permit"
    assert audit.details.unpack()["results_consumed"] == 0


async def test_unrelated_projection_update_preserves_first_ranking(database, monkeypatch, request):
    world, retrieval, entry, source = await collection(database)
    (other,) = await store_documents(world, [{"id": 2, "text": "Blue register."}])

    async def unrelated(n):
        assert n == 1
        await retrieval.index.upsert(world.request(), (other,))

    observations = after_ranking(monkeypatch, unrelated)
    results = await retrieval.execute(
        world.request(), plan_for(world, (source,), "amber", ("lexical",))
    )
    assert observations == [results]
    assert [r.object_ref for r in results] == [entry.revision_ref]
    record(request, {"raw": ["found"], "delivered": ["found"], "preparations": len(observations)})


async def test_replaced_vector_is_reread_before_its_score_is_published(
    database, monkeypatch, request
):
    from eaief.adapters.index.embedding import DeterministicEmbedder
    from eaief.ports.index_storage import index_data
    from eaief.ports.ranking import with_fields

    world, _, entry, source = await collection(database)
    index = GovernedIndex(world.service, embedder=DeterministicEmbedder("publication", 2))
    retrieval = Retrieval(index)
    async with transaction(database.store, world.ctx, False) as unit:
        available = await (await index_data(unit)).vector_available()
    if available:
        await index.upsert(
            world.ctx,
            (with_fields(entry, embedder="publication@1", dimension=2, vector=(0.0, 0.0)),),
        )

    async def update(n):
        if available and n == 1:
            await index.upsert(
                world.request(),
                (with_fields(entry, embedder="publication@1", dimension=2, vector=(4.0, 4.0)),),
            )

    observations = after_ranking(monkeypatch, update)
    (actual,) = await retrieval.execute(
        world.request(), plan_for(world, (source,), "amber", ("vector",))
    )
    record(
        request,
        {
            "raw_scores": [rows[0].score for rows in observations],
            "published_score": actual.score,
            "delivered": actual.outcome,
        },
    )
    if available:
        assert len(observations) == 2 and observations[0][0].score > observations[1][0].score
        assert actual == observations[1][0] and actual.object_ref == entry.revision_ref
    else:
        assert (
            observations == [(actual,)] and actual.outcome == "unavailable" and actual.score is None
        )


async def test_two_authority_changes_deny_without_a_third_preparation(
    database, monkeypatch, request
):
    from eaief.kernel.errors import PolicyDenied
    from tests.policy.examples import permit

    world, retrieval, entry, source = await collection(database)

    async def change_policy(n):
        assert n <= 2
        await world.install(permit("retrieval.query", id=f"public-reader-{n}"))

    observations = after_ranking(monkeypatch, change_policy)
    with pytest.raises(PolicyDenied) as refused:
        await retrieval.execute(world.request(), plan_for(world, (source,), "amber", ("lexical",)))
    assert [[r.object_ref for r in rows] for rows in observations] == [[entry.revision_ref]] * 2
    decision, audit, _ = await world.evidence(refused.value.decision)
    assert decision.effect == "deny" and audit.decision.id == decision.id
    async with transaction(database.store, world.ctx, False) as unit:
        assert await (await unit.repository(RetrievalPlan)).count() == 0
        assert await (await unit.repository(RetrievalResult)).count() == 0
    record(request, {"raw": ["found", "found"], "published": [], "decision": decision.effect})
