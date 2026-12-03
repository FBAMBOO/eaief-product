"""Run these synthetic stalls only by explicit path in a child pytest process."""

import asyncio
from threading import Event, Thread

import pytest


def test_healthy():
    assert sum((1, 2)) == 3


def blocked_worker():
    Event().wait()


async def unfinished():
    Thread(target=blocked_worker, daemon=True).start()
    await asyncio.Event().wait()


def test_stall_in_call():
    asyncio.run(unfinished())


@pytest.fixture
def resource():
    yield
    asyncio.run(unfinished())


def test_stall_in_teardown(resource):
    pytest.fail("Synthetic failure before the stalled teardown.")
