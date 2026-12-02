"""Read immutable Git blobs with plumbing commands in a separate, empty bare repository."""

import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from pydantic import Field

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.kernel.source_errors import SourceRefused, SourceRule
from eaief.ports.source_manifest import Capture
from eaief.ports.source_runtime import SourceBinding

from .base import Inventory, Options, SnapshotConnector
from .local import media_type


class GitOptions(Options):
    root: str
    commit: str = Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


class GitConnector(SnapshotConnector):
    """Read one local full commit ID without loading worktree configuration, hooks or filters."""

    name = "git"

    def __init__(self, options: GitOptions, binding: SourceBinding) -> None:
        super().__init__(options, binding)
        self.root = Path(options.root).resolve()
        self.commit = options.commit

    def _capture(self) -> Capture:
        git = shutil.which("git")
        if not git:
            raise InvalidValue("Git is unavailable.")
        directory = self.root / ".git" if (self.root / ".git").is_dir() else self.root
        objects = directory / "objects"
        if (
            not objects.is_dir()
            or objects.resolve() != objects
            or any((objects / "info" / name).exists() for name in ("alternates", "http-alternates"))
        ):
            raise InvalidValue("Use a self-contained local object directory.")
        # Git's object directory is the only input visible to the private repository.
        # Reject symlinks even within pack and loose-object subdirectories.
        for parent, subdirs, names in os.walk(objects):
            if any((Path(parent) / name).is_symlink() for name in (*subdirs, *names)):
                raise InvalidValue("Linked object storage is outside the source scope.")
        env = {
            k: v
            for k, v in os.environ.items()
            if k in ("PATH", "SystemRoot", "SYSTEMROOT", "WINDIR")
        }
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_ALLOW_PROTOCOL="",
            GIT_NO_REPLACE_OBJECTS="1",
            GIT_TERMINAL_PROMPT="0",
            GIT_OPTIONAL_LOCKS="0",
            GIT_NO_LAZY_FETCH="1",
        )
        inventory = Inventory(self.options)
        with TemporaryDirectory() as scratch:

            def run(*args: str) -> bytes:
                return subprocess.run(
                    [git, *args],
                    cwd=scratch,
                    env=env,
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    timeout=30,
                ).stdout

            run(
                "init",
                "--bare",
                "--template=",
                "--object-format=" + ("sha256" if len(self.commit) == 64 else "sha1"),
                ".",
            )
            env["GIT_OBJECT_DIRECTORY"] = str(objects)
            if run("cat-file", "-t", self.commit).strip() != b"commit":
                raise InvalidValue("Pin a commit object.")
            # Stream the tree and stop as soon as the configured budget is exceeded.
            with subprocess.Popen(
                [git, "ls-tree", "-rzl", self.commit],
                cwd=scratch,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            ) as proc:
                assert proc.stdout is not None
                try:
                    pending = b""
                    while chunk := proc.stdout.read(8192):
                        *entries, pending = (pending + chunk).split(b"\0")
                        if len(pending) > self.options.max_snapshot_bytes:
                            raise SourceRefused(SourceRule.MAX_SNAPSHOT_BYTES)
                        for entry in entries:
                            head, path = entry.split(b"\t", 1)
                            mode, kind, oid, length = head.split()
                            if mode not in (b"100644", b"100755") or kind != b"blob":
                                continue
                            locator = os.fsdecode(path)
                            media = media_type(locator)
                            if not length.isdigit() or not re.fullmatch(
                                rb"[0-9a-f]{40}|[0-9a-f]{64}", oid
                            ):
                                inventory.refuse(locator, media, "unreadable")
                                continue
                            size = int(length)
                            if size > self.options.max_record_bytes:
                                inventory.refuse(locator, media, "oversized", size)
                                continue
                            try:
                                raw = run("cat-file", "blob", oid.decode("ascii"))
                            except (OSError, subprocess.SubprocessError):
                                inventory.refuse(locator, media, "unreadable", size)
                            else:
                                inventory.add(locator, media, raw)
                    if pending or proc.wait(timeout=30):
                        raise InvalidValue("Git tree unavailable.")
                finally:
                    if proc.poll() is None:
                        proc.kill()
        return inventory.finish(version=self.commit)

    async def capture(self, context: RequestContext, previous: Capture | None) -> Capture:
        try:
            return await anyio.to_thread.run_sync(self._capture)
        except (OSError, UnicodeError, ValueError, subprocess.SubprocessError):
            pass
        raise InvalidValue("The pinned local repository could not be read.")
