"""Compare a consumer of published revisions with governed locator reads on both stores."""

import asyncio
import json
from dataclasses import replace

import pytest
from sqlalchemy import select

from eaief.adapters.sources.local import FileConnector
from eaief.adapters.storage.schema import outbox
from eaief.kernel.errors import MissingRecord
from eaief.model import Event, InformationObject, JsonObject, Tombstone
from eaief.ports import transaction
from eaief.services.sources import Ingestion, Sources
from tests.integration.test_source_manifest import activate, stored
from tests.policy.examples import permit

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP05-A2"),
    pytest.mark.case("published-quarantine"),
]

SUBJECT = "measurement.json"
SIBLING = "notice.txt"
ORIGINAL = b'{"level":1}'


async def published(world):
    # Start with an empty projection. Its only inputs are an ordered stream per object
    # and the exact immutable revisions named by the notices.
    streams = {}
    async with transaction(world.database.store, world.ctx, False) as unit:
        repo = await unit.repository(InformationObject)
        query = select(outbox.c.wire).order_by(outbox.c.subject, outbox.c.sequence)
        for wire in (await unit.scope.db.execute(query)).scalars():
            event = Event.model_validate_json(wire)
            if event.type == "eaief.information.validated.v1":
                obj = await repo.get(event.data.record)
                assert event.subject == obj.id
                streams.setdefault(obj.provenance.locator, []).append((obj, event.data.reason))
    return streams


async def compare(world, intake, ref, expected, revisions):
    streams = await published(world)
    visible = {k: h[-1][0] for k, h in streams.items() if h[-1][0].lifecycle_status != "revoked"}
    direct = {}
    for locator in (SUBJECT, SIBLING):
        try:
            direct[locator] = await intake.read(world.request(), ref, locator)
        except MissingRecord:
            pass
    assert visible == direct
    assert set(visible) == expected
    assert len(streams[SIBLING]) == 1 and streams[SIBLING][0][0].revision == 1
    history = streams[SUBJECT]
    assert [obj.revision for obj, _ in history] == list(range(1, revisions + 1))
    assert len({obj.id for obj, _ in history}) == 1
    return history


async def setup(world, tmp_path):
    await world.install(permit("*"))
    root = tmp_path / "readings"
    root.mkdir()
    (root / SUBJECT).write_bytes(ORIGINAL)
    (root / SIBLING).write_text("An unaffected neighbour.", encoding="utf-8")
    intake = Ingestion(Sources(world.service, {}))
    ref = await activate(world, intake.sources, "filesystem", {"root": str(root)})
    await intake.run(world.request(), ref)
    await compare(world, intake, ref, {SIBLING, SUBJECT}, 1)
    return intake, ref, root / SUBJECT


@pytest.mark.parametrize("return_by", ["release", "new_bytes", "original_bytes", "delete"])
async def test_outbox_and_locator_agree_across_quarantine(world, tmp_path, monkeypatch, return_by):
    intake, ref, path = await setup(world, tmp_path)
    capture = FileConnector.capture

    async def classified(self, ctx, previous):
        result = await capture(self, ctx, previous)
        entry = result.items[SUBJECT]
        result.items[SUBJECT] = replace(
            entry, metadata=JsonObject({"classification": "restricted"})
        )
        return result

    if return_by == "release":
        monkeypatch.setattr(FileConnector, "capture", classified)
        path.write_bytes(b'{"level":2}')
        reason = "classification"
    else:
        path.write_bytes(b"{")
        reason = "parse_failure"
    result = await intake.run(world.request(), ref)
    item = await intake.quarantine(world.request(), ref, result.snapshot, SUBJECT)
    assert item.reason == reason
    history = await compare(world, intake, ref, {SIBLING}, 2)
    assert history[-1][0].provenance == history[0][0].provenance
    assert "quarantine" in history[-1][1].lower()
    async with transaction(world.database.store, world.ctx, False) as unit:
        assert not await (await unit.repository(Tombstone)).list()

    before = await world.chain()
    await intake.run(world.request(), ref)
    assert await world.chain() == before + 1
    assert await compare(world, intake, ref, {SIBLING}, 2) == history

    if return_by == "release":
        source = (await intake.sources.read(world.request(), ref)).source
        ref = await intake.sources.assign(world.request(), ref, source.authority, "restricted")
        assert await intake.release(world.request(), ref, result.snapshot, SUBJECT)
    else:
        if return_by == "delete":
            path.unlink()
        else:
            path.write_bytes(ORIGINAL if return_by == "original_bytes" else b'{"level":3}')
        await intake.run(world.request(), ref)
    expected = {SIBLING} if return_by == "delete" else {SIBLING, SUBJECT}
    final = await compare(world, intake, ref, expected, 3)
    async with transaction(world.database.store, world.ctx, False) as unit:
        tombstones = await (await unit.repository(Tombstone)).list()
    assert [t.locator for t in tombstones] == ([SUBJECT] if return_by == "delete" else [])
    assert final[-1][1] != history[-1][1]


@pytest.mark.resilience
async def test_interrupted_quarantine_batch_rolls_back_and_replays(world, tmp_path, monkeypatch):
    intake, ref, path = await setup(world, tmp_path)
    path.write_bytes(b"{")
    save = Ingestion._save_cursor

    async def interrupt(data, source, cursor):
        await save(data, source, cursor)
        if cursor.phase != "changes" or cursor.position:
            raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(Ingestion, "_save_cursor", staticmethod(interrupt))
        with pytest.raises(asyncio.CancelledError):
            await intake.run(world.request(), ref)
    cursor = json.loads((await stored(world, "ingestion_cursors"))[0]["document"])
    assert cursor["phase"] == "changes" and not cursor["position"]
    assert not await stored(world, "source_quarantine")
    await compare(world, intake, ref, {SUBJECT, SIBLING}, 1)
    async with transaction(world.database.store, world.ctx, False) as unit:
        objects = await (await unit.repository(InformationObject)).list()
        assert sorted(o.revision for o in objects) == [1, 1]
    await Ingestion(intake.sources).run(world.request(), ref)
    assert len(await stored(world, "source_quarantine")) == 1
    await compare(world, intake, ref, {SIBLING}, 2)
