"""Conflicts are immutable, atomic aggregates with decisions that cover explicit time intervals."""

from datetime import timedelta

import pytest

from eaief.kernel.errors import IllegalTransition, InvalidValue
from eaief.model import Conflict
from eaief.ports import transaction
from tests.catalog.examples import Workshop, finding, witnesses

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-04"),
    pytest.mark.case("T-AC04-P"),
]


async def test_conflict_open_decide_reopen_and_retain_every_witness(world):
    w = await Workshop(world).install()
    base = world.database.clock.now()
    records = {"a": finding(value="yes"), "b": finding(value="no")}
    source = await w.source(records, ["kiln"], "inspection")
    await w.ingest(source)
    await w.derive(source)
    first = await w.resolve("kiln", "inspection", base, base)
    assert first.kind == "conflict" and first.conflict and len(first.witnesses) == 2
    assert not await w.derive(source)
    by_name = {e.locator: ref for e, ref in await witnesses(world)}
    now = w.later()
    stop = base + timedelta(days=2)
    with pytest.raises(InvalidValue):
        await w.catalogue.resolve_conflict(
            world.request(), first.conflict, by_name["a.json"], stop, base
        )
    decision = await w.catalogue.resolve_conflict(
        world.request(), first.conflict, by_name["a.json"], base, stop
    )
    assert (decision.id, decision.revision) == (first.conflict.id, 2)
    with pytest.raises(IllegalTransition):
        await w.catalogue.resolve_conflict(world.request(), decision, by_name["a.json"], base, stop)
    assert await w.resolve("kiln", "inspection", base, base) == first
    won = await w.resolve("kiln", "inspection", base, now)
    assert (won.kind, won.value, won.witnesses) == ("fact", "yes", first.witnesses)
    assert (await w.resolve("kiln", "inspection", stop, now)).kind == "conflict"
    newer = w.later()
    records["c"] = finding(value="deferred")
    source = await w.sources.configure(world.request(), source, w.configuration(records), {})
    await w.ingest(source)
    await w.derive(source)
    assert await w.resolve("kiln", "inspection", base, newer) == won
    reopened = await w.resolve("kiln", "inspection", newer, newer)
    assert (reopened.kind, reopened.conflict.id, reopened.conflict.revision) == (
        "conflict",
        decision.id,
        3,
    )
    assert len(reopened.witnesses) == 3 and await w.resolve("kiln", "inspection", base, now) == won
    async with transaction(world.database.store, world.ctx, False) as unit:
        history = await (await unit.repository(Conflict)).history(decision.id)
    assert [r.status for r in history] == ["open", "resolved", "open"]
    assert (
        history[1].prevailing == by_name["a.json"]
        and history[1].decision_validity.recorded_at == now
    )
    from eaief.model import Validation

    async with transaction(world.database.store, world.ctx, False) as unit:
        decisions = [
            item
            for item in await (await unit.repository(Validation)).list()
            if item.target == decision
        ]
    assert len(decisions) == 1 and decisions[0].evidence == (by_name["a.json"],)
    assert history[0].witnesses == history[1].witnesses == first.witnesses


async def test_failed_open_rolls_back_all_witnesses_outbox_and_consumer_positions(
    world, monkeypatch
):
    import json

    from sqlalchemy import select

    from eaief.adapters.storage.schema import outbox
    from eaief.model import Evidence
    from eaief.services.catalog import conflicts
    from tests.integration.test_catalogue_history import indices

    w = await Workshop(world).install()
    source = await w.source(
        {"one": finding(value=1), "two": finding(value=2)}, ["kiln"], "inspection"
    )
    await w.ingest(source)

    async def published():
        async with transaction(world.database.store, world.ctx, False) as unit:
            return [
                doc["type"]
                for raw in await unit.scope.db.scalars(
                    select(outbox.c.wire).filter_by(tenant=world.ctx.tenant)
                )
                if (doc := json.loads(raw))["type"].startswith("eaief.conflict.")
            ]

    before = await indices(world)
    emit = conflicts.notice

    async def interrupt(*args):
        await emit(*args)
        raise OSError("Stopped after conflict publication.")

    with monkeypatch.context() as patch:
        patch.setattr(conflicts, "notice", interrupt)
        with pytest.raises(OSError):
            await w.derive(source)
    assert await indices(world) == before and await published() == []
    async with transaction(world.database.store, world.ctx, False) as unit:
        assert (
            await (await unit.repository(Conflict)).count()
            == await (await unit.repository(Evidence)).count()
            == 0
        )
    assert await w.derive(source) == 2 and await w.derive(source) == 0
    assert await published() == ["eaief.conflict.opened.v1"]


async def test_late_correction_can_reopen_a_decided_cohort(world):
    from eaief.kernel.canonical import canonical_json
    from eaief.services.catalog import Binding

    w = await Workshop(world).install()
    start = world.database.clock.now()
    bound = Binding.model_validate_json(
        canonical_json(w.binding.model_dump(mode="json") | {"valid_from": "start"})
    )

    def value(n):
        return finding(value=n) | {"start": start.isoformat()}

    docs = {"a": value(1), "b": value(2)}
    source = await w.source(docs, ["kiln"], "inspection", binding=bound)
    await w.ingest(source)
    await w.derive(source)
    original = await w.resolve("kiln", "inspection", start, start)
    refs = {e.locator: r for e, r in await witnesses(world)}
    decided = w.later()
    await w.catalogue.resolve_conflict(
        world.request(), original.conflict, refs["a.json"], start, None
    )
    corrected = w.later()
    source = await w.sources.configure(
        world.request(), source, w.configuration(docs | {"b": value(3)}), {}
    )
    await w.ingest(source)
    await w.derive(source)
    disagreement = await w.resolve("kiln", "inspection", start, corrected)
    assert disagreement.conflict.id == original.conflict.id and disagreement.conflict.revision == 3
    assert len(disagreement.witnesses) == 2 and refs["b.json"] not in disagreement.witnesses
    assert (await w.resolve("kiln", "inspection", start, decided)).value == 1
