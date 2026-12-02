"""Read the published manifest independently of the connector, on both storage engines."""

import hashlib
import json

import pytest
from sqlalchemy import event, select

from eaief.adapters.sources.local import FileConnector, FileOptions
from eaief.adapters.storage.blobs import FileBlobStore
from eaief.adapters.storage.schema import source_indexes
from eaief.kernel.errors import MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import ChangeCursor, JsonObject
from eaief.model.state_machines import SourceState
from eaief.ports import transaction
from eaief.ports.source_manifest import MANIFEST_PAGE_SIZE
from eaief.ports.source_runtime import FeedPosition, SourceBinding
from eaief.services.sources import Sources
from tests.policy.examples import permit
from tests.sources.connectors import registered

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP05-A3"),
    pytest.mark.case("stored-manifest"),
]


def ref(snap):
    return Ref("other_registered", snap.id, 1, snap.tenant)


async def activate(world, service, name, options, refs=None):
    target = await registered(world, service, name, options, refs)
    for state in (SourceState.VALIDATED, SourceState.ACTIVE):
        target = await service.transition(world.request(), target, state)
    return target


async def stored(world, name):
    async with transaction(world.database.store, world.ctx, False) as unit:
        return (await unit.scope.db.execute(select(source_indexes[name]))).mappings().all()


def address(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


async def test_manifest_pages_blob_growth_and_single_record_reads(world, tmp_path, monkeypatch):
    await world.install(permit("source.read"))
    service = Sources(world.service, {})
    root = tmp_path / "notices"
    root.mkdir()
    original = {}
    for index in range(MANIFEST_PAGE_SIZE + 3):
        name = f"note-{index:04}.txt"
        original[name] = f"Sample document {index}".encode()
        (root / name).write_bytes(original[name])
    target = await activate(world, service, "filesystem", {"root": str(root)})
    first = await service.snapshot(world.request(), target)
    first_addresses = {address(data) for data in original.values()}
    assert {row["key"] for row in await stored(world, "source_blobs")} == first_addresses
    changed = sorted(original)[-1]
    (root / changed).write_bytes(b"Revised sample")
    second = await service.snapshot(world.request(), target)
    assert first.id != second.id
    assert (await service.snapshot(world.request(), target)).id == second.id
    blobs = await stored(world, "source_blobs")
    assert {r["key"] for r in blobs} == first_addresses | {address(b"Revised sample")}
    assert all(address(r["document"]) == r["key"] for r in blobs)
    entries = await stored(world, "source_entries")
    assert len(entries) == 2 * len(original)
    for row in entries:
        item = json.loads(row["document"])
        raw = (
            b"Revised sample"
            if row["owner"].endswith(second.id) and row["key"] == changed
            else original[row["key"]]
        )
        assert (item["locator"], item["media_type"], item["size"], item["content_digest"]) == (
            row["key"],
            "text/plain",
            len(raw),
            address(raw),
        )
    headers = await stored(world, "source_views")
    assert len(headers) == 3
    assert all(
        "items" not in json.loads(r["document"]) and b"note-0000" not in r["document"]
        for r in headers
    )

    binding = SourceBinding(target, world.database.clock, service.archive, {}, {}, service.archive)
    connector = FileConnector(FileOptions(root=str(root)), binding)
    delivered = {}
    cursor = None
    while True:
        page = await connector.discover(world.ctx, ref(second), cursor, 37)
        assert len(page.records) <= 37
        for record in page.records:
            assert record.locator not in delivered
            delivered[record.locator] = record.raw_bytes(80)
        cursor = page.next_cursor
        if cursor is None:
            break
    assert delivered == original | {changed: b"Revised sample"}
    diff = ChangeCursor(
        id=world.service.ids.new("cur"),
        tenant=target.tenant,
        revision=1,
        created_at=world.database.clock.now(),
        created_by=world.ctx.principal,
        source=target,
        position=FeedPosition(first.id, second.id).encode(),
    )
    batch = await connector.change_feed(world.ctx, diff, 2)
    assert [(r.locator, r.raw_bytes(80)) for r in batch.records] == [(changed, b"Revised sample")]
    assert not batch.next_cursor and not await connector.tombstones(world.ctx, diff, 2)

    statements = []

    def measured(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "source_" in statement:
            statements.append(statement)

    engine = world.database.store.engine.sync_engine
    event.listen(engine, "before_cursor_execute", measured)
    try:
        historic = await connector.fetch(world.ctx, ref(first), changed)
    finally:
        event.remove(engine, "before_cursor_execute", measured)
    assert historic.raw_bytes(80) == original[changed]
    assert len(statements) == 2
    assert "source_entries" in statements[0] and "source_blobs" in statements[1]

    def live_access(*args, **kwargs):
        pytest.fail("An archived fetch opened the configured live source")

    with monkeypatch.context() as patch:
        patch.setattr(FileConnector, "__init__", live_access)
        statements.clear()
        event.listen(engine, "before_cursor_execute", measured)
        try:
            assert await service.fetch(world.request(), target, ref(first), changed) == historic
        finally:
            event.remove(engine, "before_cursor_execute", measured)
        assert sum("source_entries" in sql for sql in statements) == 1
        assert sum("source_blobs" in sql for sql in statements) == 1
        assert sum("source_settings" in sql for sql in statements) == 1
        assert all("source_views" not in sql and "source_pages" not in sql for sql in statements)


async def test_blob_precedes_atomic_manifest_and_retained_reads_use_no_live_source(
    world, tmp_path, monkeypatch
):
    from eaief.adapters.storage.sources import SQLSourceData

    await world.install(permit("source.read"))
    root = tmp_path / "inputs"
    root.mkdir()
    path = root / "notice.txt"
    path.write_bytes(b"Edition one")
    service = Sources(world.service, {}, blobs=FileBlobStore(tmp_path))
    target = await activate(world, service, "filesystem", {"root": str(root)})
    snap = await service.snapshot(world.request(), target)
    original_put = SQLSourceData.put
    path.write_bytes(b"Edition two")

    async def stop_at_publication(data, collection, owner, key, value):
        if collection == "source_views" and key == "latest":
            raise StorageConflict("Interrupted publication.")
        await original_put(data, collection, owner, key, value)

    before = [list(await stored(world, table)) for table in ("source_entries", "source_views")]
    with monkeypatch.context() as patch:
        patch.setattr(SQLSourceData, "put", stop_at_publication)
        with pytest.raises(StorageConflict, match="publication"):
            await service.snapshot(world.request(), target)
    assert [
        list(await stored(world, table)) for table in ("source_entries", "source_views")
    ] == before
    assert await service.archive.blobs.get(world.ctx, address(b"Edition two")) == b"Edition two"
    second = await service.snapshot(world.request(), target)
    assert second.id != snap.id
    path.unlink()
    root.rmdir()
    for state in (SourceState.SUSPENDED, SourceState.REVOKED):
        target = await service.transition(world.request(), target, state)
        with pytest.raises(StorageConflict):
            await service.snapshot(world.request(), target)
        for snapshot, expected in ((snap, b"Edition one"), (second, b"Edition two")):
            assert (
                await service.fetch(world.request(), target, ref(snapshot), "notice.txt")
            ).raw_bytes(100) == expected
        with pytest.raises(MissingRecord):
            await service.fetch(world.request(), target, ref(snap), "absent.txt")


async def test_pin_verifies_the_returned_bytes_even_with_a_faulty_blob_adapter(world, monkeypatch):
    await world.install(permit("source.read"))
    service = Sources(world.service, {})
    target = await activate(world, service, "memory", {"records": {"notice.txt": "Original"}})
    snap = await service.snapshot(world.request(), target)
    entry = await service.archive.entry(world.ctx, target, ref(snap), "notice.txt")

    async def altered(ctx, digest):
        return b"Modified"

    with monkeypatch.context() as patch:
        patch.setattr(service.archive.blobs, "get", altered)
        with pytest.raises(StorageIntegrity):
            await entry.record(world.ctx, ref(snap), service.archive.blobs)
    assert (await entry.record(world.ctx, ref(snap), service.archive.blobs)).raw_bytes(
        20
    ) == b"Original"


async def test_long_portable_locator_keeps_a_bounded_database_key_and_exact_paging(world):
    import random
    import string

    generator = random.Random(41)
    key = "long-" + "".join(generator.choices(string.ascii_letters + string.digits, k=7200))
    await world.install(permit("source.read"))
    service = Sources(world.service, {})
    target = await activate(
        world, service, "memory", {"records": {key: "Long key", "next": "Next"}}
    )
    snap = await service.snapshot(world.request(), target)
    first = await service.discover(world.request(), target, ref(snap), None, 1)
    assert first.records[0].locator == key and first.next_cursor
    assert (
        await service.discover(world.request(), target, ref(snap), first.next_cursor, 1)
    ).records[0].locator == "next"
    assert (await service.fetch(world.request(), target, ref(snap), key)).raw_bytes(
        20
    ) == b"Long key"


async def test_competing_publication_keeps_the_newer_completed_capture(
    world, tmp_path, monkeypatch
):
    import anyio

    await world.install(permit("source.read"))
    service = Sources(world.service, {})
    root = tmp_path / "source"
    root.mkdir()
    file = root / "notice.txt"
    file.write_bytes(b"First")
    target = await activate(world, service, "filesystem", {"root": str(root)})
    original = await service.snapshot(world.request(), target)
    pending, proceed = anyio.Event(), anyio.Event()
    publish = service.archive.publish_manifest

    async def delay(ctx, source, snapshot, header, capture):
        if b"Middle" in capture.blobs.values():
            pending.set()
            await proceed.wait()
        await publish(ctx, source, snapshot, header, capture)

    monkeypatch.setattr(service.archive, "publish_manifest", delay)

    async def outdated():
        with pytest.raises(StorageConflict):
            await service.snapshot(world.request(), target)

    file.write_bytes(b"Middle")
    with anyio.fail_after(15):
        async with anyio.create_task_group() as group:
            group.start_soon(outdated)
            await pending.wait()
            file.write_bytes(b"Final")
            newest = await service.snapshot(world.request(), target)
            proceed.set()
    assert (await service.snapshot(world.request(), target)).id == newest.id
    assert (await service.fetch(world.request(), target, ref(original), "notice.txt")).raw_bytes(
        10
    ) == b"First"
    assert len(await stored(world, "source_entries")) == 2


async def test_memory_input_settings_are_bounded_and_reused_across_source_revisions(world):
    await world.install(permit("source.read"))
    service = Sources(world.service, {})
    values = {f"fixture-{i:03}.txt": f"Fixture document {i}" for i in range(MANIFEST_PAGE_SIZE + 3)}
    target = await activate(world, service, "memory", {"records": values})
    rows = await stored(world, "source_settings")
    headers = [
        json.loads(r["document"]) for r in rows if r["owner"] == target.id and r["key"].isdigit()
    ]
    assert len(headers) == 3 and all("records" not in h["configuration"] for h in headers)
    inputs = [json.loads(r["document"]) for r in rows if r["owner"].startswith(target.id + "/")]
    texts = {
        r["key"]: json.loads(r["document"])["value"]
        for r in rows
        if r["owner"] == "memory-input-values"
    }
    assert {row["locator"]: texts[row["value_ref"]] for row in inputs} == values
    assert len(inputs) == len(texts) == len(values)
    assert (await service.read(world.request(), target)).configuration.unpack() == {
        "records": values
    }
    first = await service.snapshot(world.request(), target)
    replacement = {"revised.txt": "Next edition"}
    changed = await service.configure(
        world.request(), target, JsonObject({"records": replacement}), {}
    )
    second = await service.snapshot(world.request(), changed)
    assert (await service.read(world.request(), target)).configuration.unpack() == {
        "records": values
    }
    assert (await service.read(world.request(), changed)).configuration.unpack() == {
        "records": replacement
    }
    assert (await service.fetch(world.request(), changed, ref(first), "fixture-000.txt")).raw_bytes(
        80
    ) == b"Fixture document 0"
    assert (await service.fetch(world.request(), changed, ref(second), "revised.txt")).raw_bytes(
        80
    ) == b"Next edition"
