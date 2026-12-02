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

    from eaief.kernel.errors import StorageError

    store = FileBlobStore(tmp_path)
    ctx = context()

    def interrupt(source, destination):
        assert source.is_file() and not destination.exists()
        raise OSError("Simulated interruption")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(StorageError):
            await store.put(ctx, b"Synthetic bytes")
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]
    address = await store.put(ctx, b"Synthetic bytes")
    assert await store.get(ctx, address) == b"Synthetic bytes"
