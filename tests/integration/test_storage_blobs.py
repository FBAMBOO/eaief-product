import pytest

from eaief.adapters.storage.blobs import FileBlobStore
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageIntegrity
from eaief.ports.testing import check_blobs
from tests.storage.examples import context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP03-A1"),
    pytest.mark.case("tenant-blob-store"),
]


async def test_filesystem_blobs_are_atomic_isolated_and_verified(tmp_path, anyio_backend):
    from tests.storage.examples import together

    store = FileBlobStore(tmp_path)
    owner, other = context("../escaped"), context("STUDIO")
    content = b"English synthetic observation."
    results = []

    async def store_again(_):
        results.append(await store.put(owner, content))

    await together(12, store_again)
    assert len(set(results)) == 1
    await check_blobs(store, owner, other, content)
    address = results[0]
    assert await store.put(other, content) == address
    files = list(tmp_path.rglob(address[7:]))
    assert len(files) == 2 and len([p for p in tmp_path.rglob("*") if p.is_file()]) == 2
    files[0].write_bytes(b"Changed bytes")
    tenants = (
        (owner, other)
        if files[0].parent.parent.name == owner.tenant.encode().hex()
        else (other, owner)
    )
    assert files[0].read_bytes() == b"Changed bytes"
    with pytest.raises(StorageIntegrity):
        await store.get(tenants[0], address)
    with pytest.raises(StorageIntegrity):
        await store.put(tenants[0], content)
    assert await store.get(tenants[1], address) == content
    with pytest.raises(MissingRecord):
        await store.get(context("studio"), address)
    with pytest.raises(InvalidValue):
        await store.get(owner, "../../escaped")


async def test_failed_publication_leaves_no_partial_blob_and_retry_succeeds(
    tmp_path, anyio_backend, monkeypatch
):
    import os
    from errno import EACCES

    from eaief.kernel.errors import StorageError

    store = FileBlobStore(tmp_path)
    ctx = context()
    fault = PermissionError(EACCES, "Synthetic publication error", str(tmp_path / "private-name"))

    def interrupt(source, destination):
        assert source.is_file() and not destination.exists()
        raise fault

    with monkeypatch.context() as patch:
        for operation in ("replace", "rename" if os.name == "nt" else "link"):
            patch.setattr(os, operation, interrupt)
        with pytest.raises(StorageError) as refused:
            await store.put(ctx, b"Synthetic bytes")
    assert refused.value.__cause__ is fault
    assert refused.value.problem_details() == {
        "type": "urn:eaief:problem:storage-error",
        "status": 500,
        "title": "Storage failure",
        "detail": "Could not publish the blob.",
    }
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]
    address = await store.put(ctx, b"Synthetic bytes")
    assert await store.get(ctx, address) == b"Synthetic bytes"


async def test_sql_blobs_are_immutable_and_deduplicated_within_each_tenant(world):
    import hashlib
    from dataclasses import replace

    from sqlalchemy import select, update

    from eaief.adapters.storage.schema import source_indexes
    from eaief.ports import transaction

    blobs = world.database.store.blobs
    other = replace(world.ctx, tenant="second-workshop")
    raw = b"Shared sample"
    await check_blobs(blobs, world.ctx, other, raw)
    key = "sha256:" + hashlib.sha256(raw).hexdigest()
    assert await blobs.put(other, raw) == key
    table = source_indexes["source_blobs"]
    async with transaction(world.database.store, world.ctx, False) as unit:
        own = (
            (await unit.scope.db.execute(select(table).where(table.c.tenant == world.ctx.tenant)))
            .mappings()
            .all()
        )
    assert [(row["key"], row["document"]) for row in own] == [(key, raw)]
    async with transaction(world.database.store, world.ctx) as unit:
        await unit.scope.db.execute(
            update(table)
            .where(table.c.tenant == world.ctx.tenant, table.c.key == key)
            .values(document=b"Different")
        )
    with pytest.raises(StorageIntegrity):
        await blobs.get(world.ctx, key)
    with pytest.raises(StorageIntegrity):
        await blobs.put(world.ctx, raw)
    assert await blobs.get(other, key) == raw
    with pytest.raises(InvalidValue):
        await blobs.get(other, "invalid-address")
