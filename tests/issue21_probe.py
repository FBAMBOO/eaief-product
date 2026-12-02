"""Temporary observation of the two unmodified pytest entry points on synthetic SQLite fixtures."""

import asyncio
import json
import os
import platform
import sys
import time
import traceback
from contextvars import ContextVar
from functools import wraps
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

REPETITIONS = int(os.environ.get("ISSUE21_REPETITIONS", "1"))
OUTPUT = Path(os.environ["ISSUE21_OUTPUT"])
CALL = ContextVar("measured_call", default=None)


def describe(error):
    chain = []
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        chain.append(
            {
                "type": type(error).__name__,
                "message": str(getattr(error, "orig", error)),
                "sqlite_code": getattr(error, "sqlite_errorcode", None),
                "frames": [
                    [Path(frame.filename).name, frame.name, frame.lineno]
                    for frame in traceback.extract_tb(error.__traceback__)[-7:]
                ],
            }
        )
        error = error.__cause__ or error.__context__
    return chain


def emit(stream, key, value, show):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    line = json.dumps({**key, stream: value}, separators=(",", ":"))
    with (OUTPUT / (stream + ".jsonl")).open("a", encoding="utf-8") as file:
        file.write(line + "\n")
    if show:
        print("ISSUE21", line, flush=True)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    result = (yield).get_result()
    if result.when == "call":
        item.issue21_result = result.outcome


@pytest.fixture(autouse=True, params=range(1, REPETITIONS + 1), ids=lambda i: f"rep{i:03}")
async def issue21_probe(world, monkeypatch, request):
    from eaief.adapters.storage import SQLStore, SQLUnit
    from eaief.adapters.storage.schema import audit_entries
    from eaief.kernel.errors import PolicyDenied
    from eaief.services.policy import enforcement

    mixed = request.node.originalname == "test_concurrent_enforcement_produces_one_record_per_call"
    key = {
        "case": "twelve" if mixed else "six",
        "rep": request.param,
        "python": platform.python_version(),
        "run": os.environ.get("GITHUB_RUN_ID", "local"),
        "sha": os.environ.get("GITHUB_SHA", "local"),
    }
    calls, engines = [], set()
    start = time.perf_counter()

    def stamp():
        return round(time.perf_counter() - start, 6)

    def timed(owner, method, label, after=None):
        original = getattr(owner, method)

        @wraps(original)
        async def observed(*args, **kwargs):
            call = CALL.get()
            if call is None:
                return await original(*args, **kwargs)
            name = label(*args, **kwargs) if callable(label) else label
            if name is None:
                return await original(*args, **kwargs)
            span = {"stage": name, "start": stamp()}
            call["spans"].append(span)
            try:
                value = await original(*args, **kwargs)
                if after is not None:
                    after(call, span, value)
                return value
            except BaseException as error:
                span["exception"] = describe(error)
                raise
            finally:
                span["end"] = stamp()

        monkeypatch.setattr(owner, method, observed)

    def save_raw(call, span, value):
        call["raw"].append(value.model_dump(mode="json", by_alias=True))

    def engine_ready(call, span, value):
        engine = value.adapter.engine
        if id(engine) not in engines:
            engines.add(id(engine))
            timed(engine, "decide", "engine.decide", save_raw)

    def save_stamp(call, span, value):
        span["stamp"] = value.stamp

    def evaluated(call, span, value):
        span["effect"] = value.decision.effect
        span["explanation"] = value.explanation

    timed(enforcement.Enforcement, "_prepare", "prepare", engine_ready)
    timed(enforcement.Enforcement, "_evaluate", "evaluate", evaluated)
    timed(enforcement.Enforcement, "record", "stage-record")
    timed(enforcement, "authority", "authority", save_stamp)
    timed(
        SQLStore,
        "begin",
        lambda self, context, write=True: "open-writer" if write else "open-reader",
    )
    timed(SQLUnit, "commit", lambda self: "commit-writer" if self.scope.write else "close-reader")
    timed(
        SQLUnit,
        "rollback",
        lambda self: "rollback-writer" if self.scope.write else "rollback-reader",
    )
    timed(
        AsyncConnection,
        "exec_driver_sql",
        lambda self, sql, *a, **kw: sql if sql in {"BEGIN", "BEGIN IMMEDIATE"} else None,
    )

    # The active exception is still available here, before 'raise PolicyDenied(...) from None'.
    def refusal(*args, **kwargs):
        call = CALL.get()
        if call is not None:
            call["before_translation"] = describe(sys.exception())
        return PolicyDenied(*args, **kwargs)

    monkeypatch.setattr(enforcement, "PolicyDenied", refusal)
    enforce = enforcement.Enforcement.enforce

    @wraps(enforce)
    async def observed_enforce(service, ctx, action, resource, **kwargs):
        if not mixed and service is world.service:
            return await enforce(service, ctx, action, resource, **kwargs)
        call = {"call": len(calls) + 1, "action": action, "start": stamp(), "raw": [], "spans": []}
        calls.append(call)
        token = CALL.set(call)
        try:
            decision = await enforce(service, ctx, action, resource, **kwargs)
            call["delivery"] = {
                "path": "returned",
                "id": decision.id,
                "effect": decision.effect,
                "digest": decision.digest,
            }
            return decision
        except PolicyDenied as error:
            call["delivery"] = {"path": "refused", "id": error.decision, "effect": "deny"}
            raise
        except BaseException as error:
            call["delivery"] = {"path": "raised", "exception": describe(error)}
            raise
        finally:
            call["end"] = stamp()
            CALL.reset(token)

    monkeypatch.setattr(enforcement.Enforcement, "enforce", observed_enforce)
    yield

    # Read committed chain bytes on a fresh transaction, independently of record() and the revision repository.
    verified = await world.chain()
    async with world.database.admin.connect() as connection:
        rows = await connection.execute(
            select(audit_entries.c.sequence, audit_entries.c.chain_digest, audit_entries.c.wire)
            .where(audit_entries.c.tenant == world.ctx.tenant)
            .order_by(audit_entries.c.sequence)
        )
        ledger = [
            {"sequence": n, "digest": digest, "entry": json.loads(wire)} for n, digest, wire in rows
        ]
    by_decision = {row["entry"]["decision"]["id"]: row["entry"] for row in ledger}
    unmatched = []
    absent = []
    for call in calls:
        delivery = call["delivery"]
        entry = by_decision.get(delivery.get("id"))
        if entry is None:
            absent.append(call["call"])
        if delivery["path"] == "returned" and delivery["effect"] in {
            "permit",
            "permit_with_obligations",
        }:
            if (
                entry is None
                or entry["outcome"] != delivery["effect"]
                or entry["action"] != call["action"]
                or entry["details"]["decision_digest"] != delivery["digest"]
            ):
                unmatched.append(call["call"])
    status = getattr(request.node, "issue21_result", "no call result")
    show = status != "passed" or bool(unmatched)
    summary = {
        "status": status,
        "calls": len(calls),
        "verified_chain": verified,
        "unrecorded_calls": absent,
        "unrecorded_permits": len(unmatched),
        "unmatched_permit_calls": unmatched,
        "properties": dict(request.node.user_properties),
        "clock": time.get_clock_info("monotonic").resolution,
        "loop_resolution": getattr(asyncio.get_running_loop(), "_clock_resolution", None),
        "elapsed": max((c["end"] for c in calls), default=0)
        - min((c["start"] for c in calls), default=0),
    }
    emit("summary", key, summary, show)
    for call in calls:
        ident = key | {"call": call["call"], "action": call["action"]}
        emit(
            "raw",
            ident,
            {k: v for k, v in call.items() if k not in {"delivery", "call", "action"}},
            show,
        )
        emit("delivery", ident, call["delivery"], show)
    for entry in ledger:
        emit("audit", key, entry, show)
    if unmatched:
        pytest.exit(
            f"STOP: {len(unmatched)} permit deliveries lack matching committed audit records",
            returncode=83,
        )
    assert verified == len(ledger) and len(calls) == (12 if mixed else 6)
