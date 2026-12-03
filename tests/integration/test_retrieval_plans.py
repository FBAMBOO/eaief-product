"""Stored observations are scoped records. Reading one rechecks the cited object and its head."""

from datetime import timedelta

import pytest

from eaief.kernel.errors import MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import RetrievalPlan, RetrievalResult
from eaief.ports import transaction
from eaief.services.registry.catalog import tenant_ref
from eaief.services.retrieval import GovernedIndex
from eaief.services.retrieval.plans import Retrieval
from tests.retrieval.examples import identifier, store_documents, workshop

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP07-A6"),
    pytest.mark.case("read-stored-retrieval"),
]


async def record(w, obj, history):
    # Insert authentic revision shapes directly. This exercises the reread independently of publication.
    ctx = w.ctx
    at = w.database.clock.now()
    decision = await w.service.enforce(ctx, "retrieval.query", tenant_ref(ctx.tenant))
    header = dict(tenant=ctx.tenant, revision=1, created_at=at, created_by=ctx.principal)
    src = Ref("source", identifier("src", 1), 1, ctx.tenant)
    plan = RetrievalPlan(
        **header,
        id=w.service.ids.new("rtp"),
        task=Ref("task", identifier("tsk", 1), 1, ctx.tenant),
        sources=(src,),
        budget=Ref("other_registered", identifier("bdg", 1), 1, ctx.tenant),
        methods=("lexical",),
        query="amber",
        filters=(),
        stop_conditions=("limit",),
        as_of=at,
        history=history,
    )
    result = RetrievalResult(
        **header,
        id=w.service.ids.new("rtr"),
        plan=Ref("retrieval_plan", plan.id, 1, ctx.tenant),
        source=src,
        access_decision=Ref("policy_decision", decision.id, 1, ctx.tenant),
        outcome="found",
        evidence=(),
        object_ref=obj,
        locator="line:1",
        method="lexical",
        score=0.5,
        returned=2,
        shortfall=1,
        notice_position=3,
    )
    async with transaction(w.database.store, ctx) as unit:
        await (await unit.repository(RetrievalPlan)).append(plan, 0)
        await (await unit.repository(RetrievalResult)).append(result, 0)
    return Ref("other_registered", result.id, 1, ctx.tenant)


async def test_read_stored_result_checks_current_acl_standing_and_original_decision(database):
    w = await workshop(database, 1)
    service = Retrieval(GovernedIndex(w.service))
    at = database.clock.now()
    first, sibling = await store_documents(
        w,
        [
            {"id": 1, "text": "Amber shelf.", "until": (at + timedelta(days=1)).isoformat()},
            {"id": 2, "text": "Amber card."},
        ],
    )
    ordinary, historical, other = [
        await record(w, entry.revision_ref, history)
        for entry, history in ((first, False), (first, True), (sibling, False))
    ]
    assert (
        await service.read_result(w.request(), ordinary, as_of=at)
    ).object_ref == first.revision_ref
    with pytest.raises(MissingRecord):
        await service.read_result(w.request(), ordinary, as_of=at + timedelta(days=1))
    view = await service.read_result(w.request(), historical, as_of=at + timedelta(days=1))
    assert (
        view.standing == ("expired",)
        and not hasattr(view, "score")
        and not hasattr(view, "returned")
    )
    await store_documents(w, [{"id": 1, "text": "Amber supplement.", "revision": 2}])
    with pytest.raises(MissingRecord):
        await service.read_result(w.request(), ordinary, as_of=at)
    assert (await service.read_result(w.request(), historical, as_of=at)).standing == (
        "superseded",
    )
    for revision, closed in enumerate(
        (
            {"acl": ["closed"]},
            {"classification": "restricted"},
            {"withheld": True},
            {"deleted": True},
        ),
        3,
    ):
        await store_documents(w, [{"id": 1, "revision": revision, "text": "Amber guide."} | closed])
        with pytest.raises(MissingRecord):
            await service.read_result(w.request(), historical, as_of=at)
        assert (
            await service.read_result(w.request(), other, as_of=at)
        ).object_ref == sibling.revision_ref
