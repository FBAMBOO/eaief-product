"""Observe filesystem barriers and public errors at the publication boundary."""

import errno
import os
import stat
from hashlib import sha256
from pathlib import Path

import pytest

from eaief.adapters.storage.blobs import FileBlobStore
from eaief.kernel.errors import StorageError, StorageIntegrity
from tests.storage.examples import context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP03-A1"),
    pytest.mark.case("durable-blob"),
]

CONTENT = b"A durable English observation."
ADDRESS = "sha256:" + sha256(CONTENT).hexdigest()


@pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0,
    reason="Search-only directory permissions require POSIX and a non-root effective user.",
)
async def test_existing_root_accepts_put_below_a_search_only_parent(tmp_path):
    parent = tmp_path / "operator-managed"
    root = parent / "store"
    root.mkdir(parents=True)
    store = FileBlobStore(root)
    owner = context()
    first = await store.put(owner, CONTENT)
    mode = stat.S_IMODE(parent.stat().st_mode)
    try:
        parent.chmod(0o311)
        with pytest.raises(PermissionError):
            list(parent.iterdir())
        assert await store.get(owner, first) == CONTENT
        second = await store.put(owner, b"A second observation.")
        assert await store.get(owner, second) == b"A second observation."
    finally:
        parent.chmod(mode)


async def test_provision_flushes_new_parents_and_confirms_the_root_on_repeat(tmp_path, monkeypatch):
    from eaief.adapters.storage import blobs

    root = tmp_path / "new" / "store"
    store = FileBlobStore(root)
    flushed = []
    sync = blobs._sync_directory

    def observe(directory):
        sync(directory)
        if directory in root.parents:
            flushed.append(directory)

    monkeypatch.setattr(blobs, "_sync_directory", observe)
    blobs.provision_blob_root(root)
    assert root.is_dir()
    if os.name == "posix":
        assert flushed[-2:] == [tmp_path, root.parent]
    flushed.clear()
    blobs.provision_blob_root(root)
    assert flushed == ([root.parent] if os.name == "posix" else [])
    flushed.clear()
    assert await store.put(context(), CONTENT) == ADDRESS
    assert flushed == []
    assert await store.get(context(), ADDRESS) == CONTENT


async def test_publication_syncs_the_name_and_new_ancestors(tmp_path, monkeypatch):
    from eaief.adapters.storage.blobs import provision_blob_root

    root = tmp_path / "new" / "store"
    provision_blob_root(root)
    owner = context("Library" * 8)
    store = FileBlobStore(root)
    synced = []
    sync = os.fsync

    def observe(fd):
        info = os.fstat(fd)
        sync(fd)
        synced.append((info, any(root.rglob(ADDRESS[7:]))))

    monkeypatch.setattr(os, "fsync", observe)
    assert await store.put(owner, CONTENT) == ADDRESS
    (final,) = root.rglob(ADDRESS[7:])
    assert await store.get(owner, ADDRESS) == CONTENT
    assert any(stat.S_ISREG(info.st_mode) and not visible for info, visible in synced)
    if os.name == "posix":
        for directory in final.parents:
            assert any(os.path.samestat(info, directory.stat()) for info, _ in synced), directory
            if directory == root:
                break
        assert not any(os.path.samestat(info, root.parent.stat()) for info, _ in synced)
        assert any(
            os.path.samestat(info, final.parent.stat()) and visible for info, visible in synced
        )
    else:
        assert not any(stat.S_ISDIR(info.st_mode) for info, _ in synced)


@pytest.mark.parametrize("barrier", ["published-name", "tenant-parent", "store-root"])
async def test_failed_durability_barrier_withholds_success_until_fresh_put(
    tmp_path, monkeypatch, barrier
):
    root = tmp_path / "store"
    root.mkdir()
    owner = context()
    store = FileBlobStore(root)
    leaf = root / owner.tenant.encode().hex() / "blobs"
    directory = {
        "published-name": leaf,
        "tenant-parent": leaf.parent,
        "store-root": root,
    }[barrier]
    error = OSError(errno.EIO, "Synthetic flush failure", str(directory))
    sync = os.fsync

    def fail_barrier(fd):
        info = os.fstat(fd)
        if os.name == "posix":
            if (
                stat.S_ISDIR(info.st_mode)
                and directory.exists()
                and os.path.samestat(info, directory.stat())
            ):
                raise error
        elif stat.S_ISREG(info.st_mode):
            raise error
        sync(fd)

    with monkeypatch.context() as fault:
        fault.setattr(os, "fsync", fail_barrier)
        for _ in range(2):
            with pytest.raises(StorageError) as refused:
                await store.put(owner, CONTENT)
            assert refused.value.__cause__ is error
            assert (
                refused.value.problem_details()
                == StorageError("Could not publish the blob.").problem_details()
            )
        if os.name == "posix":
            assert (leaf / ADDRESS[7:]).read_bytes() == CONTENT
            assert await store.get(owner, ADDRESS) == CONTENT
        else:
            assert not (leaf / ADDRESS[7:]).exists()
    assert await store.put(owner, CONTENT) == ADDRESS
    assert await store.get(owner, ADDRESS) == CONTENT


@pytest.mark.parametrize("winner", [CONTENT, b"Edited bytes."], ids=["intact", "corrupt"])
async def test_cleanup_failure_preserves_prior_refusal_and_redacts_the_problem(
    tmp_path, monkeypatch, winner
):
    owner = context()
    store = FileBlobStore(tmp_path)
    failure = PermissionError(errno.EACCES, "Synthetic cleanup denial", str(tmp_path / "private"))
    sync, unlink = os.fsync, Path.unlink
    staged = []

    def install_winner(fd):
        sync(fd)
        if stat.S_ISREG(os.fstat(fd).st_mode):
            (file,) = (path for path in tmp_path.rglob("*") if path.is_file())
            staged.append(file)
            file.with_name(ADDRESS[7:]).write_bytes(winner)

    def refuse_cleanup(file, **kwargs):
        if file in staged:
            raise failure
        return unlink(file, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(os, "fsync", install_winner)
        fault.setattr(Path, "unlink", refuse_cleanup)
        with pytest.raises(StorageError) as refused:
            await store.put(owner, CONTENT)
    assert type(refused.value) is StorageError
    assert refused.value.__cause__ is failure
    assert isinstance(failure.__context__, StorageIntegrity) == (winner != CONTENT)
    assert (
        refused.value.problem_details()
        == StorageError("Could not publish the blob.").problem_details()
    )
    assert staged[0].read_bytes() == CONTENT
    assert staged[0].with_name(ADDRESS[7:]).read_bytes() == winner
    if winner == CONTENT:
        assert await store.get(owner, ADDRESS) == CONTENT
    else:
        with pytest.raises(StorageIntegrity):
            await store.get(owner, ADDRESS)
    other = context("Other Library")
    assert await store.put(other, CONTENT) == ADDRESS
    assert await store.get(other, ADDRESS) == CONTENT
