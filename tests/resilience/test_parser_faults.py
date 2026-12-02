"""Parser, batch checkpoint and object delivery outcomes under inspection faults."""

import asyncio
import json

import pytest
from sqlalchemy import select

from eaief.adapters.parsers.core import DocumentParser
from eaief.adapters.storage.schema import audit_entries, outbox, revisions, source_indexes
from eaief.kernel.errors import MissingRecord, StorageIntegrity
from eaief.kernel.source_errors import DestinationRefused, SourceRule
from eaief.ports import transaction
from eaief.services.sources import Ingestion
from tests.integration.test_quarantine_publication import SIBLING, SUBJECT, published, setup
from tests.integration.test_source_manifest import address, stored
from tests.sources.intake import rows

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.resilience,
    pytest.mark.ac("WP05-A4"),
    pytest.mark.case("inspection-faults"),
]

UPDATED = b'{"level":2}'


@pytest.mark.parametrize(
    "fault",
    [
        StorageIntegrity,
        MemoryError,
        pytest.param(lambda: DestinationRefused(SourceRule.HOST), id="parser-destination-refusal"),
        asyncio.CancelledError,
    ],
)
async def test_inspection_fault_preserves_batch_and_clean_retry_serves_update(
    world, tmp_path, monkeypatch, fault
):
    intake, source, path = await setup(world, tmp_path)
    before = await rows(world)
    original = await intake.read(world.request(), source, SUBJECT)
    path.write_bytes(UPDATED)
    (path.parent / "a.txt").write_bytes(b"Prepared before the fault.")
    parse = DocumentParser.parse
    prepared = []
    checkpoint = (await stored(world, "ingestion_cursors"))[0]["document"]
    pin = None
    error = fault()

    async def inspect(self, ctx, record):
        nonlocal pin
        prepared.append(record.locator)
        if record.locator == SUBJECT:
            pin = record.snapshot
            raise error
        return await parse(self, ctx, record)

    with monkeypatch.context() as patch:
        patch.setattr(DocumentParser, "parse", inspect)
        with pytest.raises(type(error)) as caught:
            await intake.run(world.request(), source)
    assert caught.value is error
    assert prepared == ["a.txt", SUBJECT]
    stopped = (await stored(world, "ingestion_cursors"))[0]["document"]
    interrupted = isinstance(error, asyncio.CancelledError)
    if interrupted:
        saved = json.loads(stopped)
        assert saved["phase"] == "changes" and saved["position"] is None
        assert saved["before"] == original.provenance.snapshot.id
    else:
        assert stopped == checkpoint
    assert await rows(world) == before
    assert not await stored(world, "source_quarantine")
    assert await intake.read(world.request(), source, SUBJECT) == original
    current = await intake.sources.current(world.request(), source)
    health = (await intake.sources.read(world.request(), current)).source.state
    assert health == ("active" if interrupted else "degraded")
    runs = [
        json.loads(row["document"])
        for row in await stored(world, "ingestion_runs")
        if row["key"] != "current"
    ]
    assert sorted(run["status"] for run in runs) == [
        "completed",
        "interrupted" if interrupted else "failed",
    ]

    # Change the live file again. A fresh worker must publish the pinned update first.
    latest = b'{"level":3}'
    path.write_bytes(latest)
    result = await Ingestion(intake.sources).run(world.request(), current)
    histories, _, notices = await rows(world)
    updates = histories[SUBJECT]
    assert [obj.provenance.content_digest for obj in updates] == [
        original.provenance.content_digest,
        address(UPDATED),
        address(latest),
    ]
    assert updates[1].provenance.snapshot == pin
    assert len(notices) == len(before[2]) + 3
    assert (await intake.read(world.request(), result.source, SUBJECT)) == updates[-1]
    assert (await intake.sources.read(world.request(), result.source)).source.state == "active"
    assert json.loads((await stored(world, "ingestion_cursors"))[0]["document"])["phase"] == "done"


async def test_unexpected_parser_exception_only_stores_its_class_and_delivers_siblings(
    world, tmp_path, monkeypatch
):
    intake, source, path = await setup(world, tmp_path)
    path.write_bytes(UPDATED)
    (path.parent / "malformed.json").write_bytes(b"{")
    (path.parent / "valid.json").write_bytes(b'{"answer":"Verified"}')
    parse = DocumentParser.parse
    marker = "Synthetic diagnostic that must stay private."

    class UnexpectedReaderFault(Exception):
        pass

    async def inspect(self, ctx, record):
        if record.locator == SUBJECT:
            raise UnexpectedReaderFault(marker)
        return await parse(self, ctx, record)

    with monkeypatch.context() as patch:
        patch.setattr(DocumentParser, "parse", inspect)
        run = await intake.run(world.request(), source)
    item = await intake.quarantine(world.request(), source, run.snapshot, SUBJECT)
    assert (item.reason, item.exception_type) == ("parser_exception", "UnexpectedReaderFault")
    malformed = await intake.quarantine(world.request(), source, run.snapshot, "malformed.json")
    assert malformed.reason == "parse_failure" and malformed.exception_type is None
    assert (await intake.read(world.request(), source, "valid.json")).payload.content.unpack()[
        "segments"
    ][0]["text"] == "Verified"
    assert (await intake.read(world.request(), source, SIBLING)).revision == 1
    with pytest.raises(MissingRecord):
        await intake.read(world.request(), source, SUBJECT)
    stream = (await published(world))[SUBJECT]
    assert [obj.lifecycle_status.value for obj, _ in stream] == ["raw", "revoked"]
    assert item.reason in stream[-1][1]
    async with transaction(world.database.store, world.ctx, False) as unit:
        for table in (audit_entries, outbox, revisions, *source_indexes.values()):
            records = (await unit.scope.db.execute(select(table))).mappings().all()
            assert marker not in repr(records), table.name
    assert await intake.release(world.request(), source, run.snapshot, SUBJECT)
    restored = await intake.read(world.request(), source, SUBJECT)
    assert restored.revision == 3 and restored.id == stream[0][0].id
    assert restored.provenance.content_digest == address(UPDATED)
