"""Filesystem and deterministic in-memory sources. Both preserve original bytes in the snapshot."""

import os
import stat
from pathlib import Path

import anyio
from pydantic import Field

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.ports.source_manifest import Capture
from eaief.ports.source_runtime import SourceBinding

from .base import Inventory, Options, SnapshotConnector

MEDIA = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".html": "text/html",
    ".htm": "text/html",
    ".csv": "text/csv",
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def media_type(locator: str) -> str:
    return MEDIA.get(Path(locator).suffix.lower(), "application/octet-stream")


class MemoryOptions(Options):
    records: dict[str, str] = Field(default_factory=dict, repr=False)


class MemoryConnector(SnapshotConnector):
    """Capture the configured mapping of relative locators to UTF-8 content."""

    name = "memory"

    def __init__(self, options: MemoryOptions, binding: SourceBinding) -> None:
        super().__init__(options, binding)
        self.records = dict(options.records)

    async def capture(self, context: RequestContext, previous: Capture | None) -> Capture:
        result = Inventory(self.options)
        for key, value in self.records.items():
            try:
                raw = value.encode("utf-8")
            except UnicodeError:
                result.refuse(key, media_type(key), "undecodable")
            else:
                result.add(key, media_type(key), raw)
        return result.finish()


class FileOptions(Options):
    root: str
    allow_hardlinks: bool = False


class FileConnector(SnapshotConnector):
    """Capture regular files under the registered root, refusing shared inodes by default."""

    name = "filesystem"

    def __init__(self, options: FileOptions, binding: SourceBinding) -> None:
        super().__init__(options, binding)
        self.root = Path(options.root).resolve()
        self.allow_hardlinks = options.allow_hardlinks

    def _file(self, path: Path, result: Inventory) -> None:
        key = path.relative_to(self.root).as_posix()
        media = media_type(key)
        size = None
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or path.resolve() != path:
                return
            size = info.st_size
            flags = (
                os.O_RDONLY
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_NONBLOCK", 0)
                | getattr(os, "O_BINARY", 0)
            )
            with os.fdopen(os.open(path, flags), "rb") as stream:
                opened = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(opened.st_mode)
                    or not os.path.samestat(info, opened)
                    or path.resolve() != path
                    or opened.st_size != size
                ):
                    result.refuse(key, media, "changed", opened.st_size)
                    return
                if opened.st_nlink > 1 and not self.allow_hardlinks:
                    result.refuse(key, media, "multiple_links", opened.st_size)
                    return
                if size > self.options.max_record_bytes:
                    result.refuse(key, media, "oversized", size)
                    return
                raw = stream.read(self.options.max_record_bytes + 1)
                end = os.fstat(stream.fileno())
                if end.st_nlink > 1 and not self.allow_hardlinks:
                    result.refuse(key, media, "multiple_links", end.st_size)
                    return
                if (
                    len(raw) != size
                    or end.st_nlink != opened.st_nlink
                    or end.st_size != size
                    or end.st_mtime_ns != opened.st_mtime_ns
                    or end.st_ctime_ns != opened.st_ctime_ns
                    or not os.path.samestat(end, path.lstat())
                ):
                    result.refuse(key, media, "changed", end.st_size)
                    return
        except (OSError, RuntimeError):
            result.refuse(key, media, "unreadable", size)
            return
        result.add(key, media, raw)

    def _capture(self) -> Capture:
        result = Inventory(self.options)
        if not self.root.is_dir() or self.root.resolve() != self.root:
            raise InvalidValue("Source root unavailable.")

        def fail(error: OSError) -> None:
            path = Path(error.filename) if error.filename else self.root
            if path == self.root:
                raise InvalidValue("Source directory unavailable.")
            result.refuse(
                path.relative_to(self.root).as_posix(), "application/octet-stream", "unreadable"
            )

        for directory, children, files in os.walk(self.root, onerror=fail, followlinks=False):
            parent = Path(directory)
            children[:] = sorted(n for n in children if not (parent / n).is_symlink())
            for name in sorted(files):
                self._file(parent / name, result)
        return result.finish()

    async def capture(self, context: RequestContext, previous: Capture | None) -> Capture:
        try:
            return await anyio.to_thread.run_sync(self._capture)
        except OSError:
            pass
        raise InvalidValue("The source directory could not be read.")
