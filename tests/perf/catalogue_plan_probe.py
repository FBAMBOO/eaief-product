"""Explicit SQLite measurement for issue #46. Pass this file to pytest and select 'not postgres'."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from importlib.metadata import version
from time import perf_counter_ns

import pytest
from sqlalchemy import event, func, insert, select
from sqlalchemy.exc import OperationalError

from eaief.adapters.index.statistics import refresh_statistics
from eaief.adapters.storage.records import wire
from eaief.adapters.storage.schema import catalogue_indexes, revisions
from eaief.model import Evidence, InformationObject
from eaief.ports import transaction
from eaief.ports.catalogue_storage import claim_key, micros
from eaief.ports.source_manifest import byte_address
from eaief.services.catalog.derivation import binding_key
from tests.catalog.examples import Workshop, finding, local_source
from tests.perf.test_catalogue_scale import (
    PER_FILE,
    archive_binding,
    archived_input,
    archived_wire,
    ingest_archive,
    sample_json,
)

REPETITIONS = 15
history = catalogue_indexes["catalogue_evidence"]
positions = catalogue_indexes["catalogue_positions"]


def subject(group):
    return f"machine-{group}" if group else "kiln"


def background(shape, size, number, now):
    base = now - timedelta(days=size + 1)
    if shape != "many":
        return archived_input(base, number - 1)
    group, slot = divmod(number, 5)
    # Slot zero is current, and four disjoint older intervals precede it.
    start = now if slot == 0 else now - timedelta(days=slot)
    return finding((subject(group),), number) | {
        "start": start.isoformat(),
        "end": (start + timedelta(days=1)).isoformat(),
    }


async def seed(w, shape, size, folder):
    world = w.world
    ref = await w.source({"sample": finding()}, ["kiln"], "inspection")
    await w.ingest(ref)
    assert await w.derive(ref) == 1
    now = world.database.clock.now()
    current = await w.resolve("kiln", "inspection", now, now)
    assert current.kind == "fact" and current.value == "sealed"
    if shape == "two":
        sparse = await w.source(
            {"sample": finding(("press",), "inspected")}, ["press"], "inspection"
        )
        await w.ingest(sparse)
        assert await w.derive(sparse) > 0
    folder.mkdir()
    for start in range(1, size, PER_FILE):
        rows = [background(shape, size, n, now) for n in range(start, min(start + PER_FILE, size))]
        (folder / f"history-{start}.json").write_bytes(sample_json(rows))
    groups = size // 5 if shape == "many" else 1
    archive = await local_source(w, folder, [subject(g) for g in range(groups)], ["inspection"])
    await w.catalogue.register_binding(world.request(), archive, archive_binding(w))
    await ingest_archive(w, archive)
    key = binding_key(archive, w.key)
    async with transaction(world.database.store, world.ctx) as unit:
        original = await (await unit.repository(Evidence)).get(current.witnesses[0])
        template = original.model_dump(mode="json", exclude={"digest"})
        objects = await (await unit.repository(InformationObject)).list()
        for obj in objects:
            if obj.provenance.source != archive:
                continue
            locator = obj.provenance.locator
            raw = (folder / locator).read_bytes()
            assert byte_address(raw) == obj.provenance.content_digest
            rows = json.loads(raw)
            object_ref = {"kind": "information", "id": obj.id, "tenant": obj.tenant, "revision": 1}
            versions, projection = [], []
            for i, row in enumerate(rows):
                subjects = row["subjects"]
                fields = template | {
                    "subjects": subjects,
                    "authority": template["authority"] | {"subjects": subjects},
                }
                identifier = world.service.ids.new("evd")
                digest, encoded = archived_wire(
                    fields, object_ref, f"{locator}#/{i}", row, identifier, now
                )
                if i in (0, len(rows) - 1):
                    assert wire(Evidence.model_validate_json(encoded)) == encoded
                versions.append(
                    dict(
                        tenant=obj.tenant,
                        model="Evidence",
                        identifier=identifier,
                        revision=1,
                        digest=digest,
                        wire=encoded,
                        wire_digest=byte_address(encoded),
                        state=None,
                    )
                )
                projection.append(
                    dict(
                        tenant=obj.tenant,
                        identifier=identifier,
                        binding=key,
                        object_id=obj.id,
                        claim=claim_key(tuple(subjects), "inspection"),
                        predicate="inspection",
                        recorded_at=micros(now),
                        valid_from=micros(datetime.fromisoformat(row["start"])),
                        valid_until=micros(datetime.fromisoformat(row["end"])),
                    )
                )
            await unit.scope.db.execute(insert(revisions), versions)
            await unit.scope.db.execute(insert(history), projection)
            await unit.scope.db.execute(
                insert(positions).values(
                    tenant=obj.tenant, binding=key, subject=obj.id, sequence=1, withheld=False
                )
            )
    return w.later()


@contextmanager
def statement_capture(engine, pinned):
    captured = []

    def observe(conn, cursor, sql, params, context, many):
        marker = "FROM catalogue_evidence LEFT OUTER JOIN"
        if marker in sql:
            if pinned:
                sql = sql.replace(
                    marker,
                    "FROM catalogue_evidence INDEXED BY ix_catalogue_claim LEFT OUTER JOIN",
                    1,
                )
            captured.append((sql, params))
        return sql, params

    event.listen(engine, "before_cursor_execute", observe, retval=True)
    try:
        yield captured
    finally:
        event.remove(engine, "before_cursor_execute", observe)


async def statistics(connection):
    exists = (
        await connection.exec_driver_sql(
            "SELECT count(*) FROM sqlite_schema WHERE name='sqlite_stat1'"
        )
    ).scalar_one()
    if not exists:
        return {"table_exists": False, "catalogue_evidence": []}
    rows = (
        await connection.exec_driver_sql(
            "SELECT idx, stat FROM sqlite_stat1 WHERE tbl='catalogue_evidence' ORDER BY idx"
        )
    ).all()
    return {"table_exists": True, "catalogue_evidence": [list(row) for row in rows]}


async def samples(w, at, target, value, expected, pinned):
    engine = w.world.database.store.engine.sync_engine
    durations = []
    with statement_capture(engine, pinned) as queries:
        for _ in range(REPETITIONS + 1):
            begin = perf_counter_ns()
            answer = await w.resolve(target, "inspection", at, at)
            durations.append(perf_counter_ns() - begin)
            assert answer == expected and answer.kind == "fact" and answer.value == value
    assert len(queries) == len(durations) and all(q == queries[0] for q in queries)
    sql, params = queries[0]
    async with w.world.database.admin.connect() as connection:
        plan = (await connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params)).all()
    with statement_capture(engine, pinned):
        missing = await w.resolve("unknown-machine", "inspection", at, at)
        assert missing.kind == "unknown"
    return {
        "sql": sql,
        "parameters": list(params),
        "plan": [list(row) for row in plan],
        "answer": answer.model_dump(mode="json"),
        "absent_answer": missing.model_dump(mode="json"),
        "warmup_ns": durations[0],
        "samples_ns": durations[1:],
    }


@pytest.mark.anyio
@pytest.mark.parametrize("size", [5000, 50000])
@pytest.mark.parametrize("shape", ["dense", "two", "many"])
async def test_governed_sqlite_catalogue_measurement(world, tmp_path, request, size, shape):
    assert world.database.name == "sqlite", "Select the SQLite parameter with -m 'not postgres'."
    w = await Workshop(world).install()
    at = await seed(w, shape, size, tmp_path / "history")
    target, value = ("press", "inspected") if shape == "two" else ("kiln", "sealed")
    expected = await w.resolve(target, "inspection", at, at)
    async with world.database.admin.connect() as connection:
        counts = dict(
            (
                await connection.execute(
                    select(history.c.claim, func.count())
                    .where(history.c.tenant == world.ctx.tenant)
                    .group_by(history.c.claim)
                )
            ).all()
        )
        runtime = (
            await connection.exec_driver_sql("SELECT sqlite_version(),sqlite_source_id()")
        ).one()
        options = (await connection.exec_driver_sql("PRAGMA compile_options")).scalars().all()
    assert sum(counts.values()) == size + int(shape == "two")
    count = counts[claim_key((target,), "inspection")]
    assert count == {"dense": size, "two": 1, "many": 5}[shape]
    if shape == "many":
        assert len(counts) == size // 5 and set(counts.values()) == {5}
    elif shape == "two":
        assert sorted(counts.values()) == [1, size]
    else:
        assert len(counts) == 1
    result = {
        "shape": shape,
        "scale": size,
        "rows": sum(counts.values()),
        "claims": len(counts),
        "queried_rows": count,
        "runtime": list(runtime),
        "compile_options": options,
        "sqlalchemy": version("sqlalchemy"),
        "aiosqlite": version("aiosqlite"),
        "states": {},
    }
    # Reopen independently after ordinary catalogue activity.
    with sqlite3.connect(world.database.path) as reopened:
        result["default_reopen_has_stat1"] = bool(
            reopened.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_stat1'").fetchone()
        )
    reopened.close()
    for state in ("default", "analyzed"):
        async with world.database.admin.begin() as connection:
            if state == "analyzed":
                await refresh_statistics(connection, world.database.clock)
                retrieval_only = await statistics(connection)
                assert retrieval_only == {"table_exists": True, "catalogue_evidence": []}
                result["retrieval_refresh_only"] = retrieval_only
                await connection.exec_driver_sql("ANALYZE catalogue_evidence")
                await connection.exec_driver_sql("ANALYZE catalogue_positions")
            stats = await statistics(connection)
        assert bool(stats["catalogue_evidence"]) == (state == "analyzed")
        # Alternate measurement order across the six databases.
        methods = [False, True] if (size == 5000) == (shape == "two") else [True, False]
        arms = {}
        for pin in methods:
            arms["pinned" if pin else "native"] = await samples(w, at, target, value, expected, pin)
        result["states"][state] = {"statistics": stats, **arms}
    # The same frozen native SQL must fail when a required index is unavailable.
    pinned = result["states"]["analyzed"]["pinned"]
    async with world.database.admin.connect() as connection:
        await connection.exec_driver_sql("BEGIN")
        await connection.exec_driver_sql("DROP INDEX ix_catalogue_claim")
        with pytest.raises(OperationalError, match="no such index") as refused:
            await connection.exec_driver_sql(
                "EXPLAIN QUERY PLAN " + pinned["sql"] + " /* absent */", tuple(pinned["parameters"])
            )
        await connection.rollback()
    restored = await samples(w, at, target, value, expected, True)
    result["index_control"] = {
        "missing": str(refused.value.orig),
        "restored_plan": restored["plan"],
        "restored_answer": restored["answer"],
    }
    # Verify the separately reopened file has the same statistics and SQLite runtime.
    with sqlite3.connect(world.database.path) as check:
        assert check.execute("SELECT sqlite_source_id()").fetchone() == (runtime[1],)
        stored = check.execute(
            "SELECT idx,stat FROM sqlite_stat1 WHERE tbl='catalogue_evidence' ORDER BY idx"
        ).fetchall()
        assert [list(row) for row in stored] == stats["catalogue_evidence"]
    check.close()
    request.node.user_properties.append(("catalogue_measurement", json.dumps(result)))
