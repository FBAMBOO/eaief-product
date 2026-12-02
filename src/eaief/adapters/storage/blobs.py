"""Atomic, tenant-namespaced filesystem storage for immutable byte content."""

import os
import re
import sys
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import anyio

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    StorageError,
    StorageIntegrity,
)
from eaief.ports.storage import BlobStore


def _read_bytes(path: Path) -> bytes:
    if sys.platform == "win32":
        import _winapi
        import msvcrt

        # A name can become visible before MoveFileExW releases its DELETE handle.
        # An ordinary CRT read denies delete sharing, even for this immutable file.
        share_read, share_write, share_delete = 0x1, 0x2, 0x4
        handle = _winapi.CreateFile(
            str(path),
            _winapi.GENERIC_READ,
            share_read | share_write | share_delete,
            0,
            _winapi.OPEN_EXISTING,
            0,
            0,
        )
        try:
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY)
        except OSError:
            _winapi.CloseHandle(handle)
            raise
        with os.fdopen(descriptor, "rb") as stream:
            return stream.read()
    return path.read_bytes()


def _verify_existing(destination: Path, content: bytes) -> None:
    if _read_bytes(destination) != content:
        raise StorageIntegrity("Existing bytes disagree with the blob address.")


def _sync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _provision(root: Path) -> None:
    if not root.is_dir():
        _provision(root.parent)
        root.mkdir(exist_ok=True)
    if os.name == "posix":
        # Each provisioner confirms the name, including when a competing mkdir won
        # or the preceding attempt stopped after mkdir and before a successful flush.
        _sync_directory(root.parent)


def provision_blob_root(root: Path) -> None:
    """Create and persist the configured root before starting any blob-store clients."""
    try:
        _provision(root.resolve())
    except OSError as error:
        raise StorageError("Could not provision the blob root.") from error


def _require_root(root: Path) -> None:
    message = "Provision an existing directory as the blob root before use."
    try:
        exists = root.is_dir()
    except OSError as error:
        raise ConfigurationError(message) from error
    if not exists:
        raise ConfigurationError(message)


def _claim(root: Path, destination: Path, content: bytes) -> None:
    try:
        _verify_existing(destination, content)
    except FileNotFoundError:
        pass
    else:
        return

    parent = root
    for component in destination.parent.relative_to(root).parts:
        parent /= component
        parent.mkdir(exist_ok=True)
    with ExitStack() as cleanup:
        with NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            staged = Path(stream.name)
            cleanup.callback(staged.unlink, missing_ok=True)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            if os.name == "nt":
                os.rename(staged, destination)  # Windows rename fails if the name is taken.
            else:
                os.link(staged, destination)
        except FileExistsError:
            _verify_existing(destination, content)


def _publish(root: Path, destination: Path, content: bytes) -> None:
    _require_root(root)
    _claim(root, destination, content)
    if os.name == "posix":
        # Also sync on a verified duplicate: its winner may still be flushing, or may have
        # reported a failed flush. Include newly created tenant directories through the root.
        for directory in destination.parents:
            _sync_directory(directory)
            if directory == root:
                break


class FileBlobStore(BlobStore):
    """Store blobs under an operator-controlled root. Filesystem failures raise storage problems."""

    def __init__(self, root: Path) -> None:
        try:
            self.root = root.resolve()
        except OSError as error:
            raise StorageError("Could not resolve the blob root.") from error

    def _path(self, context: RequestContext, address: str) -> Path:
        if not re.fullmatch("sha256:[0-9a-f]{64}", address):
            raise InvalidValue("Invalid blob address.")
        # Lossless, case-insensitive-filesystem-safe encoding. A path separator in a tenant
        # is data; only lowercase hex reaches the filesystem. Split long names into components.
        namespace = context.tenant.encode("utf-8").hex()
        parts = [namespace[i : i + 64] for i in range(0, len(namespace), 64)]
        return self.root.joinpath(*parts, "blobs", address[7:])

    async def put(self, context: RequestContext, content: bytes) -> str:
        address = "sha256:" + sha256(content).hexdigest()
        destination = self._path(context, address)

        try:
            await anyio.to_thread.run_sync(_publish, self.root, destination, content)
        except (FileNotFoundError, NotADirectoryError) as error:
            _require_root(self.root)
            raise StorageError("Could not publish the blob.") from error
        except OSError as error:
            raise StorageError("Could not publish the blob.") from error
        return address

    def _load(self, context: RequestContext, address: str) -> bytes:
        _require_root(self.root)
        return _read_bytes(self._path(context, address))

    async def get(self, context: RequestContext, address: str) -> bytes:
        try:
            value = await anyio.to_thread.run_sync(self._load, context, address)
        except FileNotFoundError as error:
            _require_root(self.root)
            raise MissingRecord("Blob unavailable.") from error
        except NotADirectoryError as error:
            _require_root(self.root)
            raise StorageError("Could not read the blob.") from error
        except OSError as error:
            raise StorageError("Could not read the blob.") from error
        if "sha256:" + sha256(value).hexdigest() != address:
            raise StorageIntegrity("Stored bytes disagree with the blob address.")
        return value
