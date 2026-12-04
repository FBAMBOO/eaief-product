"""Verify that unfinished calls and finalizers fail through the normal pytest configuration."""

import asyncio
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import aiosqlite
import pytest

from tests.stall_diagnostics import dump_tasks

pytestmark = pytest.mark.contract
PROBE = "tests/contract/probes/stalled_item.py"


@pytest.mark.parametrize("node", ["test_stall_in_call", "test_stall_in_teardown"])
def test_stalled_item_exits_with_stacks_and_healthy_item_passes(node):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--no-cov",
            "--color=no",
            "-v",
            "-o",
            "faulthandler_timeout=2",
            f"{PROBE}::test_healthy",
            f"{PROBE}::{node}",
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "test_healthy PASSED" in result.stdout
    assert f"Stalled pytest item: {PROBE}::test_healthy" not in result.stderr
    assert f"{node} PASSED" not in result.stdout
    for diagnostic in (
        f"Stalled pytest item: {PROBE}::{node}",
        "Pending asyncio task:",
        "in unfinished",
        "Timeout (",
        "in blocked_worker",
        "in run_until_complete",
        "most recent call first",
    ):
        assert diagnostic in result.stderr, result.stderr


def test_snapshot_of_held_native_call_reports_queue_and_pending_waiter():
    entered, submitted, release = Event(), Event(), Event()
    private = "private synthetic statement parameter"

    def held(value):
        entered.set()
        if not release.wait(15):
            raise AssertionError("Held sqlite call was not released")
        return value

    def snapshot():
        try:
            assert entered.wait(10) and submitted.wait(10)
            stream = StringIO()
            dump_tasks("held native control", stream)
            return stream.getvalue()
        finally:
            release.set()

    async def exercise():
        async with aiosqlite.connect(":memory:") as db:
            await db.create_function("held", 1, held)
            with ThreadPoolExecutor(max_workers=1) as executor:
                reading = executor.submit(snapshot)
                first = asyncio.create_task(
                    db.execute_fetchall("SELECT held(?)", (private,)), name="held-native"
                )
                second = asyncio.create_task(db.execute_fetchall("SELECT 7"), name="queued-native")
                loop = asyncio.get_running_loop()
                loop.call_soon(submitted.set)
                backup = loop.call_later(15, release.set)
                try:
                    assert await first == [(private,)] and await second == [(7,)]
                finally:
                    backup.cancel()
            return reading.result()

    raw = asyncio.run(exercise())
    print(raw)
    assert private not in raw and "SELECT held" not in raw
    for name in ("held-native", "queued-native"):
        assert re.search(rf"Pending asyncio task: {name}\n  Waiter: \S+\.Future state=pending", raw)
    assert "aiosqlite connection: work_queue=1 thread_alive=True" in raw
    timer = re.search(
        r"Running asyncio loop: \S+ ready=\d+ scheduled=([1-9]\d*) nearest_timer_seconds=([\d.]+)",
        raw,
    )
    assert timer and 0 < float(timer[2]) <= 15


@pytest.mark.parametrize("state", ["done", "cancelled"])
def test_snapshot_of_result_without_loop_wakeup_reports_ready_waiter(state, monkeypatch):
    armed, polling = Event(), Event()
    with asyncio.Runner(debug=False) as runner, ThreadPoolExecutor(max_workers=1) as executor:
        loop = runner.get_loop()
        waiter = loop.create_future()
        select = loop._selector.select

        def enter_poll(timeout=None):
            # Only the control observes entry into the unmodified selector or IOCP poll.
            if armed.is_set() and timeout is not None and timeout > 0:
                polling.set()
            return select(timeout)

        monkeypatch.setattr(loop._selector, "select", enter_poll)

        def snapshot():
            try:
                assert polling.wait(10)
                # Intentional control: set the result without posting a loop wake-up.
                if state == "done":
                    waiter.set_result("private synthetic result")
                else:
                    waiter.cancel()
                stream = StringIO()
                dump_tasks("unwoken result control", stream)
                return stream.getvalue()
            finally:
                loop.call_soon_threadsafe(lambda: None)

        async def blocked():
            armed.set()
            return await waiter

        async def exercise():
            task = asyncio.create_task(blocked(), name="unwoken-result")
            reading = executor.submit(snapshot)
            if state == "done":
                assert await asyncio.wait_for(task, 15) == "private synthetic result"
            else:
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 15)
            return reading.result()

        raw = runner.run(exercise())
    print(raw)
    assert "private synthetic result" not in raw
    assert re.search(
        rf"Pending asyncio task: unwoken-result\n  Waiter: \S+\.Future state={state}", raw
    )
    assert re.search(
        r"Running asyncio loop: \S+ ready=[1-9]\d* scheduled=[1-9]\d* nearest_timer_seconds=", raw
    )


def test_healthy_item_emits_no_snapshot():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--no-cov",
            "-q",
            "-o",
            "faulthandler_timeout=2",
            f"{PROBE}::test_healthy",
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=True,
    )
    assert "1 passed" in result.stdout
    assert result.stderr == ""
    assert "Stalled pytest item:" not in result.stdout


def test_unreadable_snapshot_fields_preserve_other_fields_and_suspended_frames(monkeypatch):
    class ChangingTimers:
        def __iter__(self):
            raise RuntimeError("private synthetic detail")

    class UnreadableWaiter(asyncio.Task):
        @property
        def _fut_waiter(self):
            raise AttributeError("private waiter detail")

    async def exercise():
        entered, release = asyncio.Event(), asyncio.Event()

        async def suspended_reader():
            entered.set()
            await release.wait()

        task = UnreadableWaiter(suspended_reader(), loop=asyncio.get_running_loop(), name="reader")
        await entered.wait()
        # This loop never runs. A second operation can change the diagnostic's view of a heap
        # without touching the live runner, its wake-up sockets or the native storage worker.
        sample = asyncio.BaseEventLoop()
        try:
            with monkeypatch.context() as patch:
                patch.setattr(sample, "_thread_id", 1)
                patch.setattr(sample, "_scheduled", ChangingTimers())
                patch.setattr(
                    "tests.stall_diagnostics.gc",
                    SimpleNamespace(get_objects=lambda: [sample, task]),
                )
                output = StringIO()
                dump_tasks("unreadable diagnostic", output)
                return output.getvalue()
        finally:
            sample.close()
            release.set()
            await task

    raw = asyncio.run(exercise())
    assert "ready=0 scheduled=unavailable nearest_timer_seconds=unavailable" in raw
    assert "Pending asyncio task: reader\n  Waiter: unavailable" in raw
    assert "in test_unreadable_snapshot_fields_preserve_other_fields_and_suspended_frames" in raw
    assert "suspended_reader" in raw and "private" not in raw
