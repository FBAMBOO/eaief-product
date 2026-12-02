"""Force the publication and read interleavings that a burst of tasks only samples."""

import errno
import multiprocessing
import os
import stat
import threading
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import anyio
import pytest

from eaief.adapters.storage.blobs import FileBlobStore
from eaief.kernel.errors import MissingRecord, StorageError, StorageIntegrity
from tests.storage.examples import context

pytestmark = [
    pytest.mark.integration,
    pytest.mark.ac("WP03-A1"),
    pytest.mark.case("concurrent-blob-publication"),
]

CONTENT = b"An intact English observation."
ADDRESS = "sha256:" + sha256(CONTENT).hexdigest()


def sharing_violation(path):
    error = PermissionError(errno.EACCES, "Synthetic sharing violation", str(path))
    error.winerror = 32
    return error


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["publish", "put-existing", "get"])
async def test_read_and_put_while_another_publisher_claims_the_address(
    tmp_path, monkeypatch, operation
):
    store = FileBlobStore(tmp_path)
    ctx = context()
    staged, attempt, claiming, release = (threading.Event() for _ in range(4))
    destructive = threading.Event()
    results = []
    read_bytes = Path.read_bytes

    def intercept(native, name):
        def publish(source, destination):
            if not staged.is_set():
                # The first writer has closed/flushed its private file and seen no winner.
                staged.set()
                assert attempt.wait(30)
                if name == "replace":
                    destructive.set()
                claiming.set()
                assert release.wait(30)
                if name == "replace":
                    raise sharing_violation(destination)
            return native(source, destination)

        return publish

    def read(path):
        # A Windows reader without delete sharing conflicts with a destructive publisher.
        if path.name == ADDRESS[7:] and destructive.is_set():
            raise sharing_violation(path)
        return read_bytes(path)

    async def first_writer():
        try:
            results.append(await store.put(ctx, CONTENT))
        except StorageError as error:
            results.append(error)

    with monkeypatch.context() as faults:
        for name in ("replace", "rename", "link"):
            faults.setattr(os, name, intercept(getattr(os, name), name))
        faults.setattr(Path, "read_bytes", read)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(first_writer)
            try:
                assert await anyio.to_thread.run_sync(staged.wait, 30)
                with pytest.raises(MissingRecord):
                    await store.get(ctx, ADDRESS)
                assert await store.put(ctx, CONTENT) == ADDRESS
                (winner,) = tmp_path.rglob(ADDRESS[7:])
                identity = winner.stat()
                assert read_bytes(winner) == CONTENT
                attempt.set()
                assert await anyio.to_thread.run_sync(claiming.wait, 30)
                if operation == "put-existing":
                    assert await store.put(ctx, CONTENT) == ADDRESS
                elif operation == "get":
                    assert await store.get(ctx, ADDRESS) == CONTENT
            finally:
                attempt.set()
                release.set()
    assert results == [ADDRESS]
    assert os.path.samestat(identity, winner.stat())
    assert await store.get(ctx, ADDRESS) == CONTENT


@pytest.mark.anyio
async def test_corrupt_winner_is_preserved_and_refused(tmp_path, monkeypatch):
    store = FileBlobStore(tmp_path)
    owner = context()
    sync = os.fsync

    def publish_corruption(fd):
        sync(fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return
        (staged,) = (p for p in tmp_path.rglob("*") if p.is_file())
        staged.with_name(ADDRESS[7:]).write_bytes(b"Edited observation.")

    with monkeypatch.context() as fault:
        fault.setattr(os, "fsync", publish_corruption)
        with pytest.raises(StorageIntegrity):
            await store.put(owner, CONTENT)
    (winner,) = (p for p in tmp_path.rglob("*") if p.is_file())
    assert winner.read_bytes() == b"Edited observation."
    with pytest.raises(StorageIntegrity):
        await store.get(owner, ADDRESS)
    other = context("Library")
    assert await store.put(other, CONTENT) == ADDRESS
    assert await store.get(other, ADDRESS) == CONTENT


@contextmanager
def open_during_rename(path):
    if os.name == "nt":
        import _winapi

        # A rename requests DELETE. The name is already visible before the handle is closed.
        handle = _winapi.CreateFile(str(path), 0x10000, 0x7, 0, _winapi.OPEN_EXISTING, 0, 0)
        try:
            with pytest.raises(PermissionError) as denied:
                _winapi.CloseHandle(
                    _winapi.CreateFile(
                        str(path), _winapi.GENERIC_READ, 0x3, 0, _winapi.OPEN_EXISTING, 0, 0
                    )
                )
            assert denied.value.winerror == 32
            yield
        finally:
            _winapi.CloseHandle(handle)
    else:
        with path.open("rb"):
            yield


@pytest.mark.anyio
async def test_reads_share_an_outstanding_native_publication_handle(tmp_path):
    store = FileBlobStore(tmp_path)
    owner = context()
    assert await store.put(owner, CONTENT) == ADDRESS
    (winner,) = tmp_path.rglob(ADDRESS[7:])
    with open_during_rename(winner):
        assert await store.get(owner, ADDRESS) == CONTENT
        assert await store.put(owner, CONTENT) == ADDRESS
    assert winner.read_bytes() == CONTENT


def publish_in_child(root, staged):
    sync = os.fsync

    def meet_at_publication(fd):
        sync(fd)
        if stat.S_ISREG(os.fstat(fd).st_mode):
            staged.wait(timeout=45)

    store = FileBlobStore(root)
    with patch.object(os, "fsync", meet_at_publication):
        assert anyio.run(store.put, context(), CONTENT) == ADDRESS
    assert anyio.run(store.get, context(), ADDRESS) == CONTENT


def test_independent_processes_publish_one_complete_file(tmp_path, monkeypatch):
    # Pytest importlib mode locates this test itself. Spawn must import the worker by name.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    processes = multiprocessing.get_context("spawn")
    staged = processes.Barrier(2)
    writers = [
        processes.Process(target=publish_in_child, args=(tmp_path, staged)) for _ in range(2)
    ]
    try:
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join(60)
            assert writer.exitcode == 0
    finally:
        for writer in writers:
            if writer.is_alive():
                writer.terminate()
                writer.join()
    (published,) = (p for p in tmp_path.rglob("*") if p.is_file())
    assert published.name == ADDRESS[7:] and published.read_bytes() == CONTENT


@pytest.mark.anyio
async def test_blob_read_reports_the_cause_without_disclosing_the_path(tmp_path):
    store = FileBlobStore(tmp_path)
    owner = context()
    with pytest.raises(MissingRecord) as missing:
        await store.get(owner, ADDRESS)
    assert isinstance(missing.value.__cause__, FileNotFoundError)
    assert missing.value.problem_details()["detail"] == "Blob unavailable."
    assert await store.put(owner, CONTENT) == ADDRESS
    (file,) = tmp_path.rglob(ADDRESS[7:])
    file.unlink()
    file.mkdir()
    for method, argument in ((store.get, ADDRESS), (store.put, CONTENT)):
        with pytest.raises(StorageError) as denied:
            await method(owner, argument)
        assert isinstance(denied.value.__cause__, OSError)
        assert str(tmp_path) not in str(denied.value.problem_details())
        assert file.name not in str(denied.value.problem_details())
    file.rmdir()
    assert await store.put(owner, CONTENT) == ADDRESS
    assert await store.get(owner, ADDRESS) == CONTENT
