"""Filesystem and deterministic in-memory sources. Both preserve original bytes in the snapshot."""

import os
import stat
from pathlib import Path

import anyio
from pydantic import Field

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.ports.source_runtime import SourceBinding

from .base import Capture, Inventory, Options, SnapshotConnector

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
            result.add(key, media_type(key), value.encode("utf-8"))
        return Capture(items=result.items)


class FileOptions(Options):
    root: str


class FileConnector(SnapshotConnector):
    """Capture regular files beneath a registered directory. Skip links and special files."""

    name = "filesystem"

    def __init__(self, options: FileOptions, binding: SourceBinding) -> None:
        super().__init__(options, binding)
        self.root = Path(options.root).resolve()

    def _capture(self) -> Capture:
        result = Inventory(self.options)
        if not self.root.is_dir():
            raise InvalidValue("Source root unavailable.")

        def fail(error: OSError) -> None:
            raise InvalidValue("Source directory unavailable.")

        for directory, children, files in os.walk(self.root, onerror=fail, followlinks=False):
            parent = Path(directory)
            children[:] = sorted(n for n in children if (parent / n).resolve() == parent / n)
            for name in sorted(files):
                path = parent / name
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or path.resolve() != path:
                    continue
                if info.st_size > self.options.max_record_bytes:
                    raise InvalidValue("Record exceeds the source byte limit.")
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
                    ):
                        raise InvalidValue("Source changed during capture.")
                    raw = stream.read(self.options.max_record_bytes + 1)
                    end = os.fstat(stream.fileno())
                    if (opened.st_size, opened.st_mtime_ns) != (end.st_size, end.st_mtime_ns):
                        raise InvalidValue("Source changed during capture.")
                key = path.relative_to(self.root).as_posix()
                result.add(key, media_type(key), raw)
        return Capture(items=result.items)

    async def capture(self, context: RequestContext, previous: Capture | None) -> Capture:
        try:
            return await anyio.to_thread.run_sync(self._capture)
        except OSError:
            pass
        raise InvalidValue("The source directory could not be read.")
