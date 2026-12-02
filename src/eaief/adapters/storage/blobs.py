"""Atomic, tenant-namespaced filesystem storage for immutable byte content."""

import os
import re
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import anyio

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageError, StorageIntegrity
from eaief.ports.storage import BlobStore


class FileBlobStore(BlobStore):
    """Store blobs under an operator-controlled root. Filesystem failures raise storage problems."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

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

        def write() -> None:
            temporary = None
            try:
                if destination.is_file():
                    if destination.read_bytes() != content:
                        raise StorageIntegrity("Existing bytes disagree with the blob address.")
                    return
                destination.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.replace(temporary, destination)
                except PermissionError:
                    # Windows can deny replacement while a reader has a concurrent publisher's
                    # identical destination open. The already-published bytes satisfy this write.
                    if not destination.is_file() or destination.read_bytes() != content:
                        raise
            except OSError:
                raise StorageError("Could not publish the blob.") from None
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)

        await anyio.to_thread.run_sync(write)
        return address

    async def get(self, context: RequestContext, address: str) -> bytes:
        path = self._path(context, address)
        try:
            value = await anyio.to_thread.run_sync(path.read_bytes)
        except FileNotFoundError:
            raise MissingRecord("Blob unavailable.") from None
        except OSError:
            raise StorageError("Could not read the blob.") from None
        if "sha256:" + sha256(value).hexdigest() != address:
            raise StorageIntegrity("Stored bytes disagree with the blob address.")
        return value
