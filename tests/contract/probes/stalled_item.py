"""Run these synthetic stalls only by explicit path in a child pytest process."""

import asyncio
from threading import Event, Thread
from time import sleep

import aiosqlite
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


@pytest.mark.parametrize("mode", ["asleep", "spinning"])
def test_main_thread_overruns_samples(mode):
    async def hold_worker():
        async with aiosqlite.connect(":memory:"):
            if mode == "asleep":
                sleep(30)
            else:
                while True:
                    pass

    asyncio.run(hold_worker())
