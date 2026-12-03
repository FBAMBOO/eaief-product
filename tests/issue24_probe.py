"""Instrument the unchanged issue 24 lifecycle item; only bounded synthetic fields leave pytest."""

import itertools
import json
import os
from collections import defaultdict
from functools import wraps
from pathlib import Path
from time import perf_counter

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

from eaief.adapters.sources.local import MemoryConnector
from eaief.adapters.storage import SQLStore, SQLUnit, sqlite
from eaief.adapters.storage.audit import AuditChain
from eaief.adapters.storage.outbox import EventQueue
from eaief.kernel.errors import PolicyDenied
from eaief.model import PolicyAuditRecord
from eaief.ports import transaction
from eaief.services.policy import Enforcement, enforcement
from eaief.services.sources import Sources

OUT = Path(os.environ.get("ISSUE24_OUTPUT", "observations"))


def save(group, rows):
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / (group + ".jsonl")).open("a", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, separators=(",", ":")) + "\n")


def failure_types(exc):
    """Sample types even across a suppressed context. Never serialize exception text."""
    result = []
    while exc is not None and len(result) < 8:
        result.append(type(exc).__name__)
        exc = exc.__cause__ or exc.__context__
    return result


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    rep = (yield).get_result()
    if rep.when in ("setup", "call", "teardown"):
        save("items", [{"rep": item.callspec.params["lifecycle_probe"], "stage": rep.when,
                        "outcome": rep.outcome, "duration_s": rep.duration,
                        "exception": call.excinfo.typename if call.excinfo else None}])


@pytest.fixture(autouse=True, params=range(1, 1 + int(os.environ.get("ISSUE24_REPETITIONS", "1"))))
async def lifecycle_probe(request, world, monkeypatch):
    rep = request.param
    store = world.database.store
    checked_out = store.engine.sync_engine.pool.checkedout
    origin = perf_counter()
    rows = defaultdict(list)
    current = None
    operations = []
    ids = itertools.count(1)
    live = set()

    def now():
        return round((perf_counter() - origin) * 1000, 3)

    def put(group, **values):
        rows[group].append({"rep": rep, "call": current, **values})

    def measure(owner, method, label):
        original = getattr(owner, method)

        @wraps(original)
        async def observed(*args, **kwargs):
            phase = label(*args, **kwargs) if callable(label) else label
            start = now()
            entry = dict(stage=phase, start_ms=start, pool_before=checked_out(), active_before=len(live))
            try:
                result = await original(*args, **kwargs)
                if owner is SQLStore:
                    live.add(id(result))
                if owner is Enforcement and method == "_evaluate":
                    entry["raw_effect"] = result.raw.effect if result.raw else None
                    entry["evaluated"] = result.decision.effect
                return result
            except BaseException as exc:
                entry["exception_types"] = failure_types(exc)
                raise
            finally:
                if owner is SQLUnit and args[0].scope.closed:
                    live.discard(id(args[0]))
                put("stages", **entry, end_ms=now(), pool_after=checked_out(), active_after=len(live))

        monkeypatch.setattr(owner, method, observed)

    measure(SQLStore, "begin", lambda self, context, write=True: "writer.begin" if write else "reader.begin")
    measure(sqlite, "bind_context", lambda connection, write, timeout_ms: "writer.bind" if write else "reader.bind")
    measure(SQLUnit, "commit", lambda u: "writer.commit" if u.scope.write else "reader.commit")
    measure(SQLUnit, "rollback", lambda u: "writer.rollback" if u.scope.write else "reader.rollback")
    measure(AsyncConnection, "commit", "db.commit")
    measure(AsyncConnection, "close", "db.close")
    measure(enforcement, "authority", lambda unit, ctx: "writer.authority" if unit.scope.write else "reader.authority")
    measure(enforcement, "checkpoint", "checkpoint")
    measure(Enforcement, "_evaluate", "evaluation")
    measure(Enforcement, "record", "record")
    measure(AuditChain, "append", "audit.append")
    measure(EventQueue, "append", "outbox.append")
    measure(MemoryConnector, "revoke", "connector.revoke")
    original = Enforcement.enforce

    @wraps(original)
    async def enforce(service, ctx, action, target, **extra):
        nonlocal current
        assert current is None
        current = next(ids)
        start = now()
        before = checked_out()
        active_before = len(live)
        raw = {}
        public = {}
        try:
            result = await original(service, ctx, action, target, **extra)
            public.update(result=result.effect, decision=result.id, digest=result.digest)
            return result
        except BaseException as exc:
            raw["caught"] = failure_types(exc.__context__)
            public.update(result=type(exc).__name__, cause=type(exc.__cause__).__name__ if exc.__cause__ else None)
            if isinstance(exc, PolicyDenied):
                public["decision"] = exc.decision
            raise
        finally:
            put("raw", **raw, action=action, operation=list(operations), start_ms=start, end_ms=now(),
                deadline_s=service.timeout, pool_before=before, pool_after=checked_out(),
                active_before=active_before, active_after=len(live))
            put("delivery", **public)
            current = None

    monkeypatch.setattr(Enforcement, "enforce", enforce)

    def watch_operation(name):
        method = getattr(Sources, name)

        @wraps(method)
        async def observed(self, ctx, target, *args):
            operation = name if name == "snapshot" else "transition." + args[0].value
            operations.append(operation)
            sequence = len(rows["delivery"])
            result = "returned"
            try:
                return await method(self, ctx, target, *args)
            except BaseException as exc:
                result = type(exc).__name__
                raise
            finally:
                put("operations", operation=operation, result=result, first_call=sequence + 1,
                    last_call=len(rows["delivery"]), pool_after=checked_out(), active_after=len(live))
                operations.pop()

        monkeypatch.setattr(Sources, name, observed)

    watch_operation("transition")
    watch_operation("snapshot")
    try:
        yield
    finally:
        # Read once after the item, outside all measured requests and their budgets.
        try:
            async with transaction(store, world.ctx, False) as u:
                chain_length = await (await u.audit()).verify()
                audits = await (await u.repository(PolicyAuditRecord)).list()
            for audit in audits:
                put("audit", decision=audit.decision.id, effect=audit.outcome,
                    digest=audit.details.unpack().get("decision_digest"), chain_length=chain_length)
        finally:
            for group, records in rows.items():
                save(group, records)
