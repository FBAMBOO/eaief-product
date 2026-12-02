"""Add a known cost inside the physical writer commit for a paired synthetic schedule."""

import os

import pytest


@pytest.fixture(autouse=True)
def slow_writer(monkeypatch):
    import anyio
    from sqlalchemy.ext.asyncio import AsyncConnection

    from tests.issue21_probe import CALL

    commit = AsyncConnection.commit

    async def slow_commit(connection):
        call = CALL.get()
        if call and call["spans"][-1]["stage"] == "commit-writer":
            await anyio.sleep(float(os.environ["ISSUE21_COMMIT_DELAY"]))
        return await commit(connection)

    monkeypatch.setattr(AsyncConnection, "commit", slow_commit)
