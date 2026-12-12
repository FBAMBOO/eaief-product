"""Writers sharing a store reach SQLite's reservation in arrival order."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from eaief.adapters.storage import SQLStore, sqlite
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import StorageBusy
from tests.storage.examples import context

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


def store(timeout_ms=5000):
    engine = Mock(spec=AsyncEngine)
    engine.dialect.name = "sqlite"
    engine.connect = AsyncMock(side_effect=lambda: AsyncMock(spec=AsyncConnection))
    return SQLStore(engine, SystemClock(), timeout_ms=timeout_ms)


async def test_writers_take_turns_starting_but_readers_can_enter(monkeypatch):
    database = store()
    entered, release = asyncio.Event(), asyncio.Event()
    starts = []

    async def bind(connection, write, timeout_ms):
        name = asyncio.current_task().get_name()
        if write:
            starts.append(name)
            if name == "first":
                entered.set()
                await release.wait()

    monkeypatch.setattr(sqlite, "bind_context", bind)
    first = asyncio.create_task(database.begin(context()), name="first")
    await entered.wait()
    others = [
        asyncio.create_task(database.begin(context()), name=name) for name in ("second", "third")
    ]
    try:
        await asyncio.sleep(0)
        reader = await database.begin(context(), write=False)
        await reader.rollback()
        assert starts == ["first"]
    finally:
        release.set()
        units = await asyncio.gather(first, *others)
        for unit in units:
            await unit.rollback()
    assert starts == ["first", "second", "third"]


async def test_expired_writer_start_releases_its_turn(monkeypatch):
    database = store(timeout_ms=50)
    release = asyncio.Event()
    attempts = []

    async def bind(connection, write, timeout_ms):
        attempts.append(connection)
        await release.wait()

    monkeypatch.setattr(sqlite, "bind_context", bind)
    with pytest.raises(StorageBusy):
        async with asyncio.timeout(1):
            await database.begin(context())
    attempts[0].close.assert_awaited_once()
    release.set()
    unit = await database.begin(context())
    await unit.rollback()
    assert len(attempts) == 2
