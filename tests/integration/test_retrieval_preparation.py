"""A concurrent binding change is recoverable. Other preparation failures stay private."""

import json
from contextlib import asynccontextmanager
from contextvars import ContextVar

import anyio
import pytest
from sqlalchemy import event
from sqlalchemy.util import await_only

from eaief.kernel.errors import PolicyDenied, SnapshotConflict, StorageError
from eaief.model import PolicyAuditRecord, PolicyDecision, RetrievalPlan, RetrievalResult
from eaief.ports import transaction
from eaief.services.policy import enforcement
from eaief.services.retrieval import execution
from tests.acceptance.test_retrieval_findings import plan_for
from tests.integration.test_retrieval_publication import collection, record

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP07-A6"),
    pytest.mark.case("retrieval-preparation"),
]


async def test_first_snapshot_read_overlaps_committed_tenant_binding(
    database, monkeypatch, request
):
    world, retrieval, entry, source = await collection(database)
    plan = plan_for(world, (source,), "amber", ("lexical",))
    reading = ContextVar("reading_plan", default=False)
    first_read, peer_finished = anyio.Event(), anyio.Event()
    attempts, errors = [], []
    prepare = execution.Execution.prepare

    async def observe(run, decision):
        attempts.append(decision.id)
        token = reading.set(True)
        try:
            await prepare(run, decision)
        finally:
            reading.reset(token)

    def after_read(conn, cursor, statement, params, context, many):
        if (
            reading.get()
            and not first_read.is_set()
            and statement.lstrip().upper().startswith("SELECT")
        ):
            first_read.set()
            await_only(peer_finished.wait())

    def native_error(context):
        if reading.get():
            errors.append(getattr(context.original_exception, "sqlstate", None))

    async def peer():
        await first_read.wait()
        async with transaction(database.store, world.ctx, write=False):
            pass
        peer_finished.set()

    monkeypatch.setattr(execution.Execution, "prepare", observe)
    engine = database.store.engine.sync_engine
    event.listen(engine, "after_cursor_execute", after_read)
    event.listen(engine, "handle_error", native_error)
    try:
        async with anyio.create_task_group() as group:
            group.start_soon(peer)
            (receipt,) = await retrieval.execute(world.request(), plan)
    finally:
        event.remove(engine, "handle_error", native_error)
        event.remove(engine, "after_cursor_execute", after_read)
    assert errors == []
    assert attempts == [receipt.access_decision.id]
    assert receipt.object_ref == entry.revision_ref and receipt.outcome == "found"
    record(
        request,
        {"native_errors": errors, "preparations": len(attempts), "delivered": receipt.outcome},
    )


@pytest.mark.postgres
async def test_binding_serialization_still_allows_one_fresh_snapshot(pg_database, request):
    world, retrieval, entry, source = await collection(pg_database)
    plan = plan_for(world, (source,), "amber", ("lexical",))
    bindings, errors = [], []

    def fail_first(conn, cursor, statement, params, execution_context, many):
        if "SELECT eaief_bind_tenant_snapshot(" in statement:
            bindings.append(statement)
            if len(bindings) == 1:
                return "DO $$ BEGIN RAISE serialization_failure; END $$", ()
        return statement, params

    def observe_error(context):
        errors.append(context.original_exception.sqlstate)

    engine = pg_database.store.engine.sync_engine
    event.listen(engine, "before_cursor_execute", fail_first, retval=True)
    event.listen(engine, "handle_error", observe_error)
    try:
        (receipt,) = await retrieval.execute(world.request(), plan)
    finally:
        event.remove(engine, "handle_error", observe_error)
        event.remove(engine, "before_cursor_execute", fail_first)
    assert errors == ["40001"] and len(bindings) == 2
    assert receipt.object_ref == entry.revision_ref and receipt.outcome == "found"
    record(
        request,
        {"native_errors": errors, "snapshot_opens": len(bindings), "delivered": receipt.outcome},
    )


async def test_one_failed_preparation_publishes_nothing_and_seven_peers_succeed(
    database, monkeypatch, request, caplog
):
    world, retrieval, entry, source = await collection(database)
    plans = [plan_for(world, (source,), "amber", ("lexical",)) for _ in range(8)]
    victim = plans[0]
    victim_request = world.request()
    raw, delivered, refused = {}, {}, []
    observe = execution.Execution.observe_methods

    async def fail_after_ranking(run, unit, decision, data, position):
        await observe(run, unit, decision, data, position)
        raw[run.plan.id] = [r.outcome for r in run.delivered]
        if run.plan.id == victim.id:
            raise StorageError("Synthetic preparation failure.")

    async def caller(plan):
        if plan == victim:
            with pytest.raises(PolicyDenied) as error:
                await retrieval.execute(victim_request, plan)
            refused.append(error.value)
        else:
            (delivered[plan.id],) = await retrieval.execute(world.request(), plan)

    models = (PolicyDecision, PolicyAuditRecord, RetrievalPlan, RetrievalResult)

    async def inventory():
        async with transaction(database.store, world.ctx, write=False) as unit:
            return {
                model: {r.id: r for r in await (await unit.repository(model)).list()}
                for model in models
            }, await (await unit.audit()).verify()

    monkeypatch.setattr(execution.Execution, "observe_methods", fail_after_ranking)
    before, chain = await inventory()
    async with anyio.create_task_group() as group:
        for plan in plans:
            group.start_soon(caller, plan)
    after, final_chain = await inventory()
    new = {model: after[model].keys() - before[model].keys() for model in models}
    (denial,) = refused
    assert str(denial) == "The action is not authorised." and denial.decision
    assert raw == {plan.id: ["found"] for plan in plans}
    assert set(delivered) == {p.id for p in plans[1:]} == new[RetrievalPlan]
    assert all(
        r.outcome == "found" and r.object_ref == entry.revision_ref for r in delivered.values()
    )
    assert new[RetrievalResult] == {r.id for r in delivered.values()}
    permitted = {r.access_decision.id for r in delivered.values()}
    assert denial.decision not in after[PolicyDecision]
    assert new[PolicyDecision] == permitted
    assert all(after[PolicyDecision][d].effect == "permit" for d in permitted)
    assert {after[PolicyAuditRecord][a].decision.id for a in new[PolicyAuditRecord]} == permitted
    assert len(new[PolicyAuditRecord]) == len(permitted) == final_chain - chain == 7
    points = [json.loads(r.getMessage()) for r in caplog.records if r.name == "eaief.telemetry"]
    failures = [p["attributes"] for p in points if p["name"] == "eaief.policy.enforcement.failure"]
    (failure,) = failures
    elapsed = failure["elapsed_seconds"]
    storage = failure["storage_elapsed_seconds"]
    assert set(storage) == {"reader_checkout", "reader_begin", "reader_fetch", "reader_release"}
    assert all(seconds >= 0 for seconds in storage.values())
    assert failure == {
        "request_id": victim_request.request_id,
        "storage_elapsed_seconds": storage,
        "exception_type": "StorageError",
        "phase": "retrieval",
        "elapsed_seconds": elapsed,
    }
    assert set(elapsed) == {"reader", "evaluation", "retrieval"}
    assert all(seconds >= 0 for seconds in elapsed.values())
    record(
        request,
        {
            "raw_for_failed_plan": raw[victim.id],
            "caller": type(denial).__name__,
            "failed_plan_rows": 0,
            "peer_hits": len(delivered),
            "row_deltas": {m.__name__: len(v) for m, v in new.items()},
            "signal": failures[0],
        },
    )


@pytest.mark.parametrize("condition", ["twice", "expired", "changed_after_retry"])
async def test_snapshot_conflicts_share_the_preparation_limit_and_deadline(
    database, monkeypatch, condition
):
    world, retrieval, entry, source = await collection(database)
    plan = plan_for(world, (source,), "amber", ("lexical",))
    open_snapshot = execution.retrieval_snapshot
    opens = 0

    @asynccontextmanager
    async def snapshot(store, ctx):
        nonlocal opens
        opens += 1
        if opens == 1 or condition == "twice":
            raise SnapshotConflict("Synthetic snapshot conflict.")
        async with open_snapshot(store, ctx) as unit:
            yield unit

    monkeypatch.setattr(execution, "retrieval_snapshot", snapshot)
    if condition == "changed_after_retry":
        from tests.integration.test_retrieval_publication import after_ranking

        async def withdraw(n):
            await retrieval.index.delete(world.request(), (entry.revision_ref,))

        observations = after_ranking(monkeypatch, withdraw)
        (receipt,) = await retrieval.execute(world.request(), plan)
        assert opens == 2 and [[r.outcome for r in rows] for rows in observations] == [["found"]]
        assert receipt.outcome == "unavailable" and receipt.returned == 0
    else:
        if condition == "expired":
            monkeypatch.setattr(enforcement, "monotonic", lambda: float("inf"))
        with pytest.raises(PolicyDenied):
            await retrieval.execute(world.request(), plan)
        assert opens == (1 if condition == "expired" else 2)
        async with transaction(database.store, world.ctx, write=False) as unit:
            assert await (await unit.repository(RetrievalPlan)).count() == 0
            assert await (await unit.repository(RetrievalResult)).count() == 0


async def test_named_source_snapshot_conflict_retries_plan_and_withholds_unverified_citation(
    world, monkeypatch
):
    from eaief.kernel.errors import MissingRecord
    from eaief.kernel.refs import Ref
    from eaief.services.retrieval import GovernedIndex, external
    from eaief.services.retrieval.plans import Retrieval
    from tests.catalog.examples import Workshop

    workshop = await Workshop(world).install()
    source = await workshop.source({"note": {"title": "amber"}}, ["a"], "description")
    await workshop.ingest(source)
    index = GovernedIndex(world.service)
    await index.consume(world.request())
    retrieval = Retrieval(index, sources=workshop.sources)
    open_snapshot = external.retrieval_snapshot
    conflicts = 0

    @asynccontextmanager
    async def fail_once(store, ctx):
        nonlocal conflicts
        if conflicts == 0:
            conflicts += 1
            raise SnapshotConflict("Synthetic source snapshot conflict.")
        async with open_snapshot(store, ctx) as unit:
            yield unit

    monkeypatch.setattr(external, "retrieval_snapshot", fail_once)
    (result,) = await retrieval.execute(
        world.request(), plan_for(world, (source,), "amber", ("lexical",))
    )
    assert conflicts == 1 and result.outcome == "found"
    ref = Ref("other_registered", result.id, result.revision, world.ctx.tenant)
    conflicts = 0
    with pytest.raises(MissingRecord):
        await retrieval.read_result(world.request(), ref, as_of=world.database.clock.now())
    citation = await retrieval.read_result(world.request(), ref, as_of=world.database.clock.now())
    assert citation.object_ref == result.object_ref
