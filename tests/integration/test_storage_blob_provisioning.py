"""Separate the operator's directory barriers from a client's first publication."""

import errno
import os
from pathlib import Path
from threading import Barrier, Event

import anyio
import pytest

from eaief.adapters.storage import blobs
from eaief.kernel.errors import ConfigurationError, StorageError
from tests.storage.examples import context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP03-A1"),
    pytest.mark.case("blob-root"),
]
CONTENT = b"A provisioned observation."


async def test_competing_first_puts_refuse_an_unprovisioned_root(tmp_path, monkeypatch):
    root = tmp_path / "absent"
    store = blobs.FileBlobStore(root)
    creator_ready, release = anyio.Event(), Event()
    attempts, outcomes = [], {}
    sync = blobs._sync_directory

    def fail_creator(directory):
        if directory == root.parent:
            attempts.append(directory)
            anyio.from_thread.run_sync(creator_ready.set)
            assert release.wait(10)
            raise OSError(errno.EIO, "Synthetic root-name barrier failure")
        sync(directory)

    async def write(name):
        try:
            outcomes[name] = await store.put(context(), CONTENT)
        except (ConfigurationError, StorageError) as error:
            outcomes[name] = error.problem_details()
        finally:
            if name == "creator":
                creator_ready.set()

    monkeypatch.setattr(blobs, "_sync_directory", fail_creator)
    async with anyio.create_task_group() as group:
        group.start_soon(write, "creator")
        try:
            with anyio.fail_after(10):
                await creator_ready.wait()
                await write("competitor")
        finally:
            release.set()
    assert all(
        isinstance(value, dict) and value["type"] == "urn:eaief:problem:invalid-configuration"
        for value in outcomes.values()
    ), outcomes
    assert outcomes["creator"] == outcomes["competitor"] and str(root) not in str(outcomes)
    assert not attempts and not root.exists()


@pytest.mark.parametrize("entry", ["missing", "ordinary-file"])
async def test_put_and_get_require_an_existing_root(tmp_path, entry):
    root = tmp_path / "private-root"
    if entry == "ordinary-file":
        root.write_bytes(CONTENT)
    store = blobs.FileBlobStore(root)
    for method, argument in (
        (store.put, CONTENT),
        (store.get, "sha256:" + "a" * 64),
        (store.get, "invalid"),
    ):
        with pytest.raises(ConfigurationError) as refused:
            await method(context(), argument)
        assert root.name not in str(refused.value.problem_details())
    if entry == "ordinary-file":
        assert root.read_bytes() == CONTENT
    else:
        assert not root.exists()


async def test_put_cannot_recreate_a_root_removed_before_tenant_mkdir(tmp_path, monkeypatch):
    root = tmp_path / "store"
    root.mkdir()
    store = blobs.FileBlobStore(root)
    mkdir = Path.mkdir
    removed = False

    def remove_before_mkdir(directory, *args, **kwargs):
        nonlocal removed
        if root in directory.parents and not removed:
            removed = True
            root.rmdir()
        return mkdir(directory, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", remove_before_mkdir)
    with pytest.raises(ConfigurationError):
        await store.put(context(), CONTENT)
    assert removed and not root.exists()


@pytest.mark.parametrize("level", ["ancestor", "root"])
async def test_provision_failure_keeps_entries_and_a_new_call_completes(
    tmp_path, monkeypatch, level
):
    root = tmp_path / "new" / "store"
    target = root.parent if level == "root" else tmp_path
    sync, mkdir = blobs._sync_directory, Path.mkdir
    error = OSError(errno.EIO, "Synthetic provisioning failure", str(target))

    def fail_flush(directory):
        if directory == target:
            raise error
        sync(directory)

    def fail_mkdir(directory, *args, **kwargs):
        if directory == (root if level == "root" else root.parent):
            raise error
        return mkdir(directory, *args, **kwargs)

    with monkeypatch.context() as fault:
        if os.name == "posix":
            fault.setattr(blobs, "_sync_directory", fail_flush)
        else:
            fault.setattr(Path, "mkdir", fail_mkdir)
        with pytest.raises(StorageError) as refused:
            blobs.provision_blob_root(root)
        assert refused.value.__cause__ is error
        assert str(target) not in str(refused.value.problem_details())
        if os.name == "posix":
            assert (root if level == "root" else root.parent).is_dir()
    recovered = []

    def observe(directory):
        sync(directory)
        recovered.append(directory)

    monkeypatch.setattr(blobs, "_sync_directory", observe)
    blobs.provision_blob_root(root)
    if os.name == "posix":
        assert target in recovered and root.parent in recovered
    store = blobs.FileBlobStore(root)
    address = await store.put(context(), CONTENT)
    assert await store.get(context(), address) == CONTENT


async def test_competing_provisioners_each_complete_the_root_name_barrier(tmp_path, monkeypatch):
    root = tmp_path / "new"
    reached = Barrier(2)
    completed = []
    sync = blobs._sync_directory

    def meet_at_root(directory):
        if directory == root.parent:
            reached.wait(timeout=10)
        sync(directory)
        if directory == root.parent:
            completed.append(directory)

    monkeypatch.setattr(blobs, "_sync_directory", meet_at_root)
    async with anyio.create_task_group() as group:
        for _ in range(2):
            group.start_soon(anyio.to_thread.run_sync, blobs.provision_blob_root, root)
    assert root.is_dir()
    assert completed == ([root.parent, root.parent] if os.name == "posix" else [])
