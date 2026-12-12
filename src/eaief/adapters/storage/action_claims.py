"""Target-scoped interlocks held through external I/O without an EAIEF write transaction."""

import fcntl
import hashlib
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncEngine

from eaief.kernel.errors import ConfigurationError
from eaief.ports.action_storage import TargetClaimBusy


@asynccontextmanager
async def target_claim(engine: AsyncEngine, key: str) -> AsyncIterator[None]:
    address = hashlib.sha256(key.encode("utf-8")).digest()
    if engine.dialect.name == "postgresql":
        number = int.from_bytes(address[:8], signed=True)
        async with engine.connect() as connection:
            # Keep the authenticated session for the advisory lock, but return
            # the pool slot before any store operation or external exchange.
            await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.run_sync(Connection.detach)
            try:
                acquired = await connection.scalar(
                    text("SELECT pg_try_advisory_lock(:k)"), {"k": number}
                )
            except BaseException:
                # The server may have acquired the lock before the reply was lost.
                # A connection with uncertain session state must never be pooled.
                with anyio.CancelScope(shield=True):
                    await connection.invalidate()
                raise
            if not acquired:
                raise TargetClaimBusy("The target has an active dispatch claim.")
            try:
                yield
            finally:
                with anyio.CancelScope(shield=True):
                    try:
                        await connection.execute(
                            text("SELECT pg_advisory_unlock(:k)"), {"k": number}
                        )
                    except BaseException:
                        await connection.invalidate()
                        raise
        return

    name = engine.url.database
    if not name or name == ":memory:":
        raise ConfigurationError("A cross-process target claim requires durable storage.")
    db = Path(name).resolve()
    directory = db.with_name(db.name + ".target-locks")
    directory.mkdir(mode=0o700, exist_ok=True)
    # Stable lock inodes survive individual holders. Unlinking on release would
    # let a second process lock a new inode while an existing opener holds the old one.
    fd = os.open(
        directory / address.hex(), os.O_CLOEXEC | os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
    )
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise TargetClaimBusy("The target has an active dispatch claim.") from None
        yield
    finally:
        os.close(fd)
