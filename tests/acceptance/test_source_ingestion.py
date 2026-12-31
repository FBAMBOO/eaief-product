import hashlib

import pytest

from eaief.adapters.sources.base import SnapshotConnector
from eaief.kernel.errors import MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import SourcePage, SourceRecord
from tests.security.test_source_boundaries import audits
from tests.sources.intake import input_source, rows

pytestmark = [pytest.mark.anyio, pytest.mark.acceptance, pytest.mark.ac("AC-02")]


@pytest.mark.case("T-AC02-P")
@pytest.mark.parametrize("name", ["filesystem", "sql", "http", "git"])
async def test_incremental_objects_resolve_to_original_bytes_and_permit(
    world, tmp_path, monkeypatch, name
):
    ingestion, target, first, second, advance = await input_source(
        world, tmp_path, monkeypatch, name
    )
    initial = await ingestion.run(world.request(), target)
    target = await advance()
    updated = await ingestion.run(world.request(), target)
    histories, deleted, events = await rows(world)
    assert {t.locator for t in deleted} == first.keys() - second.keys()
    assert set(histories) == first.keys() | second.keys()
    assert len(events) == len(first) + len(second) + len(deleted)
    for key, history in histories.items():
        objects = list(history)
        if key in first:
            original = objects.pop(0)
            assert original.lifecycle_status == "raw"
            # Ruling 239.3: a deletion that follows a revision makes it unreachable for good.
            readable = key in second
            await verify(world, ingestion, original, initial, key, first[key], readable)
        if key in second:
            latest = objects.pop(0)
            await verify(world, ingestion, latest, updated, key, second[key])
            assert await ingestion.read(world.request(), target, key) == latest
            assert latest.id == history[0].id
        else:
            assert objects.pop(0).lifecycle_status == "revoked"
            with pytest.raises(MissingRecord):
                await ingestion.read(world.request(), target, key)
        assert not objects
    count = await world.chain()
    again = await ingestion.run(world.request(), target)
    assert again.snapshot == updated.snapshot
    assert await rows(world) == (histories, deleted, events)
    assert await world.chain() == count + 1


async def verify(world, ingestion, obj, run, locator, expected, readable=True):
    p = obj.provenance
    assert (p.source, p.snapshot, p.locator, p.access_decision) == (
        run.source,
        run.snapshot,
        locator,
        run.decision,
    )
    assert p.retrieved_at == world.database.clock.now()
    # A later configuration can still serve an earlier immutable snapshot, unless deleted since.
    if readable:
        fetched = await ingestion.sources.fetch(world.request(), p.source, p.snapshot, locator)
        assert fetched.raw_bytes(len(expected)) == expected
    else:
        with pytest.raises(MissingRecord):
            await ingestion.sources.fetch(world.request(), p.source, p.snapshot, locator)
    assert p.content_digest == "sha256:" + hashlib.sha256(expected).hexdigest()
    decision, audit, _ = await world.evidence(p.access_decision.id)
    assert (decision.action, decision.effect, decision.resource) == (
        "source.ingest",
        "permit",
        run.source,
    )
    assert audit.decision == p.access_decision
    segments = obj.payload.content.unpack()["segments"]
    assert segments and all(s["trust"] == "untrusted" for s in segments)


@pytest.mark.case("T-AC02-N")
@pytest.mark.parametrize("name", ["filesystem", "sql", "http", "git"])
async def test_foreign_source_tenant_and_escaped_locator_rejected_with_good_neighbours(
    world, tmp_path, monkeypatch, name
):
    ingestion, target, first, _, _ = await input_source(world, tmp_path, monkeypatch, name)
    original = SnapshotConnector.change_feed
    foreign_source = world.target("source", "src")
    other_tenant = world.service.ids.new("ten")

    async def mixed(self, ctx, position, limit):
        page = await original(self, ctx, position, limit)
        sample = page.records[0]

        def changed(**updates):
            return SourceRecord(**(sample.model_dump() | {"snapshot": sample.snapshot} | updates))

        invalid = [
            changed(source=foreign_source, locator="foreign-source"),
            changed(tenant=other_tenant, locator="foreign-tenant"),
            changed(snapshot=Ref("other_registered", sample.snapshot.id, 1, other_tenant)),
            changed(locator="../outside"),
            changed(locator="unregistered"),
        ]
        return SourcePage(records=(*invalid, *page.records), next_cursor=page.next_cursor)

    monkeypatch.setattr(SnapshotConnector, "change_feed", mixed)
    await ingestion.run(world.request(), target)
    histories, deleted, events = await rows(world)
    assert set(histories) == set(first)
    assert not deleted and len(events) == len(first)
    refusals = [
        a.details.unpack()["rules"]
        for a in await audits(world)
        if a.action == "source.ingest" and a.outcome == "deny"
    ]
    assert refusals.count(["source.record.identity"]) == 3
    assert refusals.count(["source.locator.scope"]) == 2
    for locator in first:
        assert (await ingestion.read(world.request(), target, locator)).revision == 1
