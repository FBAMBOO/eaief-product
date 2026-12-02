import json
from dataclasses import replace

import pytest

from eaief.adapters.sources.local import MemoryConnector
from eaief.kernel.errors import MissingRecord, PolicyDenied, StorageConflict
from eaief.model import JsonObject, SourcePage
from eaief.model.state_machines import SourceState
from eaief.services.sources import Ingestion, Sources
from tests.integration.test_source_manifest import activate, stored
from tests.policy.examples import permit
from tests.sources.connectors import registered
from tests.sources.intake import rows

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("WP05-A2"),
    pytest.mark.case("ingestion-revisions"),
]


async def test_replayed_digest_writes_no_revision_notice_or_record_audit(world, monkeypatch):
    await world.install(permit("*"))
    sources = Sources(world.service, {})
    ingest = Ingestion(sources)
    records = {"same.txt": "A stable observation.", "other.txt": "Before."}
    ref = await activate(world, sources, "memory", {"records": records})
    await ingest.run(world.request(), ref)
    original, _, old_events = await rows(world)
    changed = await sources.configure(
        world.request(), ref, JsonObject({"records": records | {"other.txt": "After."}}), {}
    )
    original_page = MemoryConnector.change_feed

    async def redeliver(self, ctx, cursor, limit):
        page = await original_page(self, ctx, cursor, limit)
        assert len(page.records) == 1
        same = await self.fetch(ctx, page.records[0].snapshot, "same.txt")
        return SourcePage(records=(same, *page.records), next_cursor=page.next_cursor)

    count = await world.chain()
    with monkeypatch.context() as patch:
        patch.setattr(MemoryConnector, "change_feed", redeliver)
        await ingest.run(world.request(), changed)
    histories, _, events = await rows(world)
    assert histories["same.txt"] == original["same.txt"]
    assert len(histories["other.txt"]) == 2 and len(events) == len(old_events) + 1
    assert await world.chain() == count + 1

    removed = await sources.configure(
        world.request(), changed, JsonObject({"records": {"other.txt": "After."}}), {}
    )
    await ingest.run(world.request(), removed)
    with pytest.raises(MissingRecord):
        await ingest.read(world.request(), removed, "same.txt")
    restored = await sources.configure(
        world.request(), removed, JsonObject({"records": records}), {}
    )
    await ingest.run(world.request(), restored)
    history = (await rows(world))[0]["same.txt"]
    assert [obj.revision for obj in history] == [1, 2, 3]
    assert [obj.lifecycle_status.value for obj in history] == ["raw", "revoked", "raw"]
    assert len({obj.id for obj in history}) == 1
    assert history[0].provenance.content_digest == history[2].provenance.content_digest
    assert history[0].provenance.snapshot != history[2].provenance.snapshot


async def test_ordinary_ingest_permission_and_lifecycle_are_required(world):
    sources = Sources(world.service, {})
    ingest = Ingestion(sources)
    target = await registered(world, sources)
    with pytest.raises(PolicyDenied):
        await ingest.run(world.request(), target)
    await world.install(permit("source.ingest"))
    for state in (None, SourceState.VALIDATED):
        if state is not None:
            target = await sources.transition(world.request(), target, state)
        with pytest.raises(StorageConflict):
            await ingest.run(world.request(), target)
    assert not await stored(world, "ingestion_runs")
    target = await sources.transition(world.request(), target, SourceState.ACTIVE)
    user = await world.identity.create_principal(
        world.request(), world.target("other_registered", "pri"), "Ingestion operator"
    )
    ctx = replace(world.request(), principal=user.id)
    result = await ingest.run(ctx, target)
    assert result.source == target
    for state in (SourceState.SUSPENDED, SourceState.REVOKED):
        target = await sources.transition(world.request(), target, state)
        with pytest.raises(StorageConflict):
            await ingest.run(world.request(ctx), target)


@pytest.mark.ac("WP05-A4")
async def test_quarantine_rechecks_policy_schema_and_latest_source_on_release(world):
    await world.install(permit("*"))
    sources = Sources(world.service, {})
    ingest = Ingestion(sources)
    files = {
        "good.json": '{"level":4}',
        "bad.json": '{"level":"low"}',
        "broken.json": "{",
        "deep.json": "[[[[]]]]",
        "unknown.bin": "bytes",
        "large.txt": "long notice" * 12,
    }
    rules = {
        "depth": 3,
        "json_schema": {"type": "object", "properties": {"level": {"type": "integer"}}},
    }
    options = {"records": files, "max_record_bytes": 100, "ingestion": rules}
    target = await activate(world, sources, "memory", options)
    run = await ingest.run(world.request(), target)
    reasons = {
        "bad.json": "schema_failure",
        "broken.json": "parse_failure",
        "deep.json": "nesting",
        "unknown.bin": "unsupported_media",
        "large.txt": "oversized",
    }
    histories, _, events = await rows(world)
    assert set(histories) == {"good.json"} and len(events) == 1
    for key, reason in reasons.items():
        record = await ingest.quarantine(world.request(), target, run.snapshot, key)
        assert (
            record.locator,
            record.snapshot,
            record.reason,
            record.decision,
            record.released,
        ) == (key, run.snapshot, reason, run.decision, False)
        assert record.content_digest is not None
        with pytest.raises(MissingRecord):
            await ingest.read(world.request(), target, key)
        assert not await ingest.release(world.request(), target, run.snapshot, key)
    user = await world.identity.create_principal(
        world.request(), world.target("other_registered", "pri"), "Source reader"
    )
    with pytest.raises(PolicyDenied):
        await ingest.release(
            replace(world.request(), principal=user.id), target, run.snapshot, "bad.json"
        )
    target = await sources.configure(
        world.request(), target, JsonObject(options | {"ingestion": {}}), {}
    )
    assert await ingest.release(world.request(), target, run.snapshot, "bad.json")
    assert (await ingest.quarantine(world.request(), target, run.snapshot, "bad.json")).released
    obj = await ingest.read(world.request(), target, "bad.json")
    assert (
        obj.provenance.access_decision == run.decision and obj.provenance.snapshot == run.snapshot
    )
    assert obj.payload.content.unpack()["segments"] == [
        {"locator": "json:/level", "text": "low", "trust": "untrusted"}
    ]
    target = await sources.configure(
        world.request(), target, JsonObject({"records": {"good.json": files["good.json"]}}), {}
    )
    await ingest.run(world.request(), target)
    assert not await ingest.release(world.request(), target, run.snapshot, "deep.json")
    assert not json.loads((await stored(world, "ingestion_cursors"))[0]["document"])["position"]
