"""Check the native index access path for a selective search over 10,000 real segments."""

import json
from hashlib import sha256
from time import perf_counter

import pytest
from sqlalchemy import insert, text

from eaief.adapters.index.lexical import lexical_statement
from eaief.adapters.storage.schema import retrieval_indexes
from eaief.kernel.canonical import digest
from eaief.model import SearchQuery
from eaief.ports import transaction
from eaief.services.catalog.witnesses import audience
from eaief.services.retrieval import GovernedIndex
from tests.retrieval.examples import identifier, ref, store_documents, workshop
from tests.retrieval.statistics import install_statistics

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.perf,
    pytest.mark.ac("WP07-A1"),
    pytest.mark.case("lexical-native-plan"),
]


def plan_nodes(root):
    yield root
    for child in root.get("Plans", []):
        yield from plan_nodes(child)


async def test_selective_query_uses_native_indexes_over_ten_thousand_segments(database, request):
    w = await workshop(database, 1)
    rows = []
    docs = []
    for n in range(1, 101):
        passages = []
        for line in range(1, 101):
            token = "amber" if (n, line) == (99, 7) else "chalk"
            locator = f"line:{line}"
            passages.append({"locator": locator, "text": token, "trust": "untrusted"})
            rows.append(
                {
                    "tenant": w.ctx.tenant,
                    "object_id": identifier("obj", n),
                    "revision": 1,
                    "locator_key": digest(locator),
                    "locator": locator,
                    "source_id": identifier("src", 1),
                    "head_key": digest(f"manuals/{n}.txt"),
                    "body": token,
                    "lexemes": "w" + sha256(token.encode()).hexdigest(),
                }
            )
        docs.append({"id": n, "text": passages[0]["text"], "segments": passages})
    entries = await store_documents(w, docs)
    async with transaction(database.store, w.ctx) as unit:
        await unit.scope.db.execute(insert(retrieval_indexes["index_segments"]), rows)
    index = GovernedIndex(w.service)
    query = SearchQuery(text="amber", as_of=database.clock.now(), limit=3)
    for state in ("fresh", "analyzed"):
        if state == "analyzed":
            if database.name == "postgres":
                await install_statistics(database)
            # An ordinary, repeatable maintenance batch invokes the product's statistics path.
            await index.upsert(w.ctx, entries[:32])
        await assert_native_plan(database, w, index, query, state, request)


async def assert_native_plan(database, w, index, query, state, request):
    postgres = database.name == "postgres"
    start = perf_counter()
    hits = await index.query(w.ctx, query)
    elapsed = perf_counter() - start
    assert [(h.revision_ref, h.locator) for h in hits] == [(ref(w.ctx.tenant, 99), "line:7")]
    assert elapsed < 5, elapsed
    async with transaction(database.store, w.ctx, write=False) as unit:
        con = unit.scope.db
        if postgres:
            n = await con.scalar(
                text("SELECT reltuples FROM pg_class WHERE oid='index_segments'::regclass")
            )
        else:
            n = await con.scalar(
                text("SELECT count(*) FROM sqlite_schema WHERE name='sqlite_stat1'")
            )
        assert (n > 0) == (state == "analyzed")
        view = await audience(unit, w.ctx)
        sql, params = lexical_statement(postgres, view, query, {"amber"})
        explain = "EXPLAIN (FORMAT JSON)" if postgres else "EXPLAIN QUERY PLAN"
        plan = (await unit.scope.db.execute(text(explain + " " + sql), params)).all()
    if postgres:
        nodes = list(plan_nodes(plan[0][0][0]["Plan"]))
        indexes = {n.get("Index Name") for n in nodes}
        assert {"index_postings_pkey", "index_segments_pkey"} <= indexes, [
            (n["Node Type"], n.get("Index Name"), n.get("Relation Name")) for n in nodes
        ]
        assert not any(
            n["Node Type"] == "Seq Scan" and n.get("Relation Name") == "index_segments"
            for n in nodes
        )
    else:
        assert any(
            "segment_fts VIRTUAL TABLE INDEX" in row[3] and "M" in row[3].split("INDEX", 1)[1]
            for row in plan
        ), plan
    request.node.user_properties.append((f"governed_query_seconds_{state}", elapsed))
    request.node.user_properties.append(
        (
            f"native_plan_{state}",
            json.dumps(plan[0][0] if postgres else [list(row) for row in plan]),
        )
    )
