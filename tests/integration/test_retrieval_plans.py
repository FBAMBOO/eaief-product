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


async def test_plan_cancels_native_statement_saves_unavailable_and_releases_next_query(
    database, monkeypatch, request
):
    import json
    import sqlite3

    from sqlalchemy import event

    from eaief.model import PolicyAuditRecord, PolicyDecision
    from tests.integration.test_type_registry import snapshot

    w = await workshop(database, 1)
    ctx = w.ctx
    index = GovernedIndex(w.service)
    service = Retrieval(index)
    (entry,) = await store_documents(w, [{"id": 1, "text": "Amber field manual."}])
    await index.upsert(ctx, (entry,))

    def plan(seconds):
        return RetrievalPlan(
            tenant=ctx.tenant,
            id=w.service.ids.new("rtp"),
            revision=1,
            created_by=ctx.principal,
            created_at=database.clock.now(),
            as_of=database.clock.now(),
            task=Ref("task", identifier("tsk", 1), 1, ctx.tenant),
            budget=Ref("other_registered", identifier("bdg", 1), 1, ctx.tenant),
            sources=(Ref("source", identifier("src", 1), 1, ctx.tenant),),
            methods=("lexical",),
            query="amber",
            filters=(),
            stop_conditions=("limit",),
            deadline_seconds=seconds,
            limit=2,
        )

    raw_errors = []

    def capture(exception):
        orig = exception.original_exception
        raw_errors.append(
            (getattr(orig, "sqlstate", None), getattr(orig, "sqlite_errorcode", None))
        )

    engine = database.store.engine.sync_engine
    # Each native statement would last well beyond the declared one second without cancellation.
    slow = (
        "SELECT pg_sleep(10)"
        if database.name == "postgres"
        else "WITH RECURSIVE nums(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM nums WHERE n<1000000000) SELECT max(n) FROM nums"
    )

    def slow_query(conn, cursor, statement, parameters, context, executemany):
        if "FROM " in statement and " AS source_revision," in statement:
            return slow, ()
        return statement, parameters

    before, prior_policy, prior_history = await snapshot(w)
    prior = plan(1)
    event.listen(engine, "handle_error", capture)
    event.listen(engine, "before_cursor_execute", slow_query, retval=True)
    try:
        (negative,) = await service.execute(ctx, prior)
    finally:
        event.remove(engine, "before_cursor_execute", slow_query)
        event.remove(engine, "handle_error", capture)
    assert (
        negative.outcome == "unavailable" and negative.returned == 0 and negative.object_ref is None
    )
    assert any(code == "57014" or number == sqlite3.SQLITE_INTERRUPT for code, number in raw_errors)
    request.node.user_properties.append(("native_error", json.dumps(raw_errors)))
    (positive,) = await service.execute(ctx, plan(10))
    assert positive.outcome == "found" and positive.object_ref == entry.revision_ref
    assert (positive.returned, positive.shortfall) == (1, 1)
    async with transaction(database.store, ctx, False) as unit:
        decision = await (await unit.repository(PolicyDecision)).get(negative.access_decision)
        assert decision.action == "retrieval.query" and decision.effect != "deny"
        audits = await (await unit.repository(PolicyAuditRecord)).list()
        assert any(a.decision == negative.access_decision for a in audits)
        assert await (await unit.repository(RetrievalPlan)).get(negative.plan) == prior
    after, new_policy, new_history = await snapshot(w)
    assert before.keys() == after.keys()
    assert all(before[name] == after[name] for name in before if name != "revisions")
    # The two plan/result pairs account for the four non-policy revisions.
    assert after["revisions"][0] == before["revisions"][0] + 4
    assert prior_policy["outbox"] == new_policy["outbox"] and before["outbox"] == after["outbox"]
    assert len(new_policy["revisions"] - prior_policy["revisions"]) == 4
    assert new_history["chain"] == prior_history["chain"] + 2


async def test_native_deadline_obeys_tighter_runtime_or_plan_scope():
    from math import inf
    from time import monotonic

    import anyio

    from eaief.adapters.index.deadline import statement_deadline
    from eaief.ports.index_storage import plan_deadline, query_budget

    assert plan_deadline() is None and statement_deadline() is None
    later = monotonic() + 30
    with query_budget(later):
        assert statement_deadline() == later
        with anyio.move_on_after(1) as caller:
            assert monotonic() < statement_deadline() < later
            caller.cancel()
            assert statement_deadline() == -inf
        assert statement_deadline() == later
    assert plan_deadline() is None


async def test_plan_receipt_rolls_back_all_tables_when_audit_publication_fails(world, monkeypatch):
    from eaief.kernel.errors import PolicyDenied
    from eaief.model import PolicyDecision
    from eaief.model.policy import reference
    from tests.acceptance.test_retrieval_findings import plan_for
    from tests.catalog.examples import Workshop
    from tests.integration.test_type_registry import snapshot

    w = await Workshop(world).install()
    source = await w.source({"covered": {"title": "amber"}}, ["a"], "description")
    await w.ingest(source)
    index = GovernedIndex(world.service)
    await index.consume(world.request())
    service = Retrieval(index)
    request = plan_for(world, (source,), "amber", ("lexical",))
    before = await snapshot(world)
    original = world.service.record
    observed = []

    async def interrupt(unit, ctx, decision, raw, explanation, **options):
        await original(unit, ctx, decision, raw, explanation, **options)
        observed.extend(
            [
                await (await unit.repository(RetrievalPlan)).get(
                    Ref("retrieval_plan", request.id, 1, ctx.tenant)
                ),
                await (await unit.repository(PolicyDecision)).get(reference(decision)),
            ]
        )
        raise RuntimeError("synthetic interruption after staging the audit")

    with monkeypatch.context() as patch:
        patch.setattr(world.service, "record", interrupt)
        with pytest.raises(PolicyDenied):
            await service.execute(world.ctx, request)
    assert len(observed) == 2 and observed[0] == request and observed[1].action == "retrieval.query"
    assert await snapshot(world) == before
    (positive,) = await service.execute(world.ctx, request)
    assert positive.outcome == "found" and positive.object_ref is not None


async def test_structured_method_cancels_native_read_and_persists_zero_partial_witnesses(world):
    import sqlite3

    from sqlalchemy import event

    from eaief.model import JsonObject
    from tests.acceptance.test_retrieval_findings import plan_for
    from tests.catalog.examples import Workshop, finding

    w = await Workshop(world).install()
    source = await w.source({"inspection": finding()}, ["kiln"], "inspection")
    await w.ingest(source)
    assert await w.derive(source) > 0
    known = w.later()
    spec = JsonObject(
        {"subjects": ["kiln"], "predicate": "inspection", "known_at": known.isoformat()}
    )
    service = Retrieval(GovernedIndex(world.service))

    def request(seconds):
        return plan_for(
            world, (source,), "inspection", catalogue_query=spec, deadline_seconds=seconds
        )

    raw = []

    def capture(exception):
        error = exception.original_exception
        raw.append((getattr(error, "sqlstate", None), getattr(error, "sqlite_errorcode", None)))

    engine = world.database.store.engine.sync_engine
    slow = (
        "SELECT pg_sleep(10)"
        if world.database.name == "postgres"
        else "WITH RECURSIVE work(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM work WHERE n<1000000000) SELECT max(n) FROM work"
    )

    def inject(conn, cursor, statement, parameters, context, many):
        if "FROM catalogue_records" in statement:
            return slow, ()
        return statement, parameters

    event.listen(engine, "handle_error", capture)
    event.listen(engine, "before_cursor_execute", inject, retval=True)
    try:
        (refused,) = await service.execute(world.ctx, request(1))
    finally:
        event.remove(engine, "before_cursor_execute", inject)
        event.remove(engine, "handle_error", capture)
    assert any(code == "57014" or n == sqlite3.SQLITE_INTERRUPT for code, n in raw)
    assert refused.outcome == "unavailable" and refused.returned == 0
    assert refused.evidence == () and refused.method_details is None
    (accepted,) = await service.execute(world.ctx, request(10))
    assert accepted.outcome == "found" and len(accepted.evidence) == 1
    assert accepted.method_details.unpack()["resolution"]["value"] == "sealed"


async def test_ordinary_writer_finishes_while_native_plan_reaches_its_deadline(
    database, monkeypatch, request
):
    from contextvars import ContextVar
    from time import monotonic

    import anyio
    from sqlalchemy import event

    from eaief.kernel.errors import InvalidValue
    from tests.acceptance.test_retrieval_findings import plan_for

    w = await workshop(database, 1)
    index = GovernedIndex(w.service)
    service = Retrieval(index, max_deadline_seconds=3)
    (entry,) = await store_documents(w, [{"id": 1, "text": "Amber report."}])
    await index.upsert(w.ctx, (entry,))
    source = Ref("source", identifier("src", 1), 1, w.ctx.tenant)

    def plan(seconds):
        return plan_for(w, (source,), "amber", methods=("lexical",), deadline_seconds=seconds)

    with pytest.raises(InvalidValue, match="ceiling"):
        await service.execute(w.ctx, plan(4))

    started, native_finished = anyio.Event(), anyio.Event()
    holds = []
    measuring = ContextVar("measuring_plan_writer", default=False)
    original_begin = database.store.begin

    async def timed_begin(ctx, write=True):
        unit = await original_begin(ctx, write)
        if measuring.get() and write:
            took = monotonic()
            commit = unit.commit

            async def finish():
                try:
                    await commit()
                finally:
                    holds.append(monotonic() - took)

            unit.commit = finish
        return unit

    monkeypatch.setattr(database.store, "begin", timed_begin)
    engine = database.store.engine.sync_engine

    def slow_query(conn, cursor, statement, parameters, context, executemany):
        if " AS source_revision," in statement:
            started.set()
            if database.name == "postgres":
                return "SELECT pg_sleep(10)", ()
            return (
                "WITH RECURSIVE n(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM n WHERE x<1000000000) SELECT max(x) FROM n",
                (),
            )
        return statement, parameters

    def finished(error):
        if started.is_set():
            native_finished.set()

    output = []

    async def search():
        token = measuring.set(True)
        try:
            output.extend(await service.execute(w.request(), plan(3)))
        finally:
            measuring.reset(token)

    event.listen(engine, "before_cursor_execute", slow_query, retval=True)
    event.listen(engine, "handle_error", finished)
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(search)
            with anyio.fail_after(5):
                await started.wait()
            before = monotonic()
            allowed = await w.service.enforce(
                w.request(), "retrieval.query", tenant_ref(w.ctx.tenant)
            )
            ordinary = monotonic() - before
            assert allowed.effect != "deny" and ordinary < w.service.timeout
            assert not native_finished.is_set()
    finally:
        event.remove(engine, "before_cursor_execute", slow_query)
        event.remove(engine, "handle_error", finished)
    assert native_finished.is_set()
    assert [r.outcome for r in output] == ["unavailable"]
    assert output[0].returned == 0 and output[0].object_ref is None
    assert len(holds) == 1 and holds[0] < w.service.timeout
    request.node.user_properties.extend(
        [("plan_writer_hold_seconds", holds[0]), ("ordinary_write_seconds", ordinary)]
    )
    (positive,) = await service.execute(w.request(), plan(3))
    assert positive.object_ref == entry.revision_ref


async def test_plan_discards_projection_changed_between_ranking_and_publication(
    database, monkeypatch
):
    from eaief.services.retrieval.execution import Execution
    from tests.acceptance.test_retrieval_findings import plan_for

    w = await workshop(database, 1)
    index = GovernedIndex(w.service)
    entries = await store_documents(w, [{"id": 1, "text": "Amber."}, {"id": 2, "text": "Amber."}])
    await index.upsert(w.ctx, entries)
    source = Ref("source", identifier("src", 1), 1, w.ctx.tenant)
    plan = plan_for(w, (source,), "amber", methods=("lexical",))
    observations = []
    original = Execution.prepare

    async def change_after_read(run, decision):
        await original(run, decision)
        observations.append([r.object_ref for r in run.delivered])
        if len(observations) == 1:
            await index.delete(w.request(), (entries[0].revision_ref,))

    monkeypatch.setattr(Execution, "prepare", change_after_read)
    delivered = await Retrieval(index).execute(w.ctx, plan)
    assert observations == [[e.revision_ref for e in entries], [entries[1].revision_ref]]
    assert [r.object_ref for r in delivered] == [entries[1].revision_ref]
    async with transaction(database.store, w.ctx, False) as unit:
        assert await (await unit.repository(RetrievalPlan)).count() == 1
        assert await (await unit.repository(RetrievalResult)).count() == 1
