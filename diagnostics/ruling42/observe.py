"""Outer full-suite observer for ruling 42. Capture metadata only, outside the change budget."""

import json
import os
import sqlite3
import sys
import threading
from contextlib import asynccontextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from time import perf_counter

import pytest

active = ContextVar("r42_admin", default=None)
observations = []
patch = pytest.MonkeyPatch()


def pytest_sessionstart(session):
    from aiosqlite import Connection
    from coverage import Coverage

    from eaief.adapters.storage import SQLStore
    from eaief.services.policy import enforcement

    assert Coverage.current() is not None
    original_deadline = enforcement.Enforcement._change_deadline
    original_change = enforcement.Enforcement.change
    original_init = enforcement._ChangePhases.__init__
    original_enter = enforcement._ChangePhases.enter
    original_execute = Connection._execute

    @wraps(original_change)
    async def change(self, ctx, action, *args, **kwargs):
        real_store = isinstance(self.store, SQLStore)
        row = dict(
            node=os.environ.get("PYTEST_CURRENT_TEST"),
            action=action,
            backend=self.store.engine.dialect.name if real_store else "test-double",
            phase=None,
            commit_s=None,
            driver=[],
            outcome="success",
        )
        token = active.set(row)
        try:
            return await original_change(self, ctx, action, *args, **kwargs)
        except BaseException as exc:
            row["outcome"] = type(exc).__name__
            for note in getattr(exc, "__notes__", ()):
                if note.startswith("eaief.policy.change.timeout "):
                    row["timeout"] = json.loads(note.split(" ", 1)[1])
            raise
        finally:
            # perf_counter is real even when a test installs a virtual event-loop clock.
            end = row.pop("_transaction_exit", perf_counter())
            stamp = row.pop("_commit_start", None)
            if stamp is not None:
                row["commit_s"] = end - stamp
            active.reset(token)
            observations.append(row)

    @asynccontextmanager
    async def budget(self):
        async with original_deadline(self) as phases:
            try:
                yield phases
            finally:
                row = active.get()
                if row is not None:
                    row["_transaction_exit"] = perf_counter()

    def init(self, deadline):
        original_init(self, deadline)
        row = active.get()
        if row is not None:
            row["phase"] = self.phase

    def enter(self, phase):
        original_enter(self, phase)
        row = active.get()
        if row is not None:
            row["phase"] = self.phase
            if self.phase == "commit" and "_commit_start" not in row:
                row["_commit_start"] = perf_counter()

    async def execute(self, fn, *args, **kwargs):
        row = active.get()
        if row is None or row["phase"] != "commit" or getattr(fn, "__name__", "") != "commit":
            return await original_execute(self, fn, *args, **kwargs)
        sample = {}
        queued = perf_counter()

        def timed(*args, **kwargs):
            started = perf_counter()
            sample["queue_s"] = started - queued
            sample["worker"] = threading.current_thread().name
            try:
                return fn(*args, **kwargs)
            finally:
                sample["native_s"] = perf_counter() - started
                sample["end"] = perf_counter()

        try:
            return await original_execute(self, timed, *args, **kwargs)
        finally:
            end = sample.pop("end", None)
            if end is not None:
                sample["resume_s"] = perf_counter() - end
            row["driver"].append(sample)

    patch.setattr(enforcement.Enforcement, "_change_deadline", budget)
    patch.setattr(enforcement.Enforcement, "change", change)
    patch.setattr(enforcement._ChangePhases, "__init__", init)
    patch.setattr(enforcement._ChangePhases, "enter", enter)
    patch.setattr(Connection, "_execute", execute)


def pytest_sessionfinish(session, exitstatus):
    patch.undo()
    folder = Path(os.environ["R42_RESULTS"])
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "changes.jsonl").open("w", encoding="utf-8") as stream:
        for row in observations:
            print(json.dumps(row, allow_nan=False), file=stream)
    info = dict(
        python=sys.version,
        sqlite=sqlite3.sqlite_version,
        selected=len(session.items),
        exitstatus=int(exitstatus),
        image=os.environ.get("ImageVersion"),
    )
    (folder / "suite.json").write_text(json.dumps(info), encoding="utf-8")
