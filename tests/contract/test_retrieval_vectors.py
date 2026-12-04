"""Compare real native distances and the entire delivered ranking on both projection stores."""

import os
from datetime import datetime
from fractions import Fraction
from math import dist

import pytest
from sqlalchemy import event

from eaief.adapters.index.embedding import DeterministicEmbedder
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import IndexHit, Predicate, SearchQuery
from eaief.ports import transaction
from eaief.ports.index_storage import index_data
from eaief.ports.ranking import embedding_space, with_fields
from eaief.ports.testing import IndexCase, embedder_kit, index_kit, reranker_kit
from eaief.services.retrieval import GovernedIndex
from tests.retrieval.examples import identifier, raw_inputs, ref, store_documents, workshop
from tests.storage.examples import context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.contract,
    pytest.mark.ac("WP07-A1"),
    pytest.mark.case("exact-vector-and-fusion"),
]


class ExactCounts(DeterministicEmbedder):
    """Integral coordinates keep analytical equal distances equal in native float32."""

    async def embed(self, context, texts):
        return tuple(
            tuple(
                float(value.casefold().count(term))
                for term in ("seal", "amber", "sample", "hidden")
            )
            for value in texts
        )


class Reverse:
    async def rerank(self, context, query, hits):
        return hits[::-1]


class Invent(Reverse):
    async def rerank(self, context, query, hits):
        if not hits:
            return ()
        return (*hits, with_fields(hits[0], revision_ref=ref(context.tenant, 999)))


async def test_equal_vectors_last_bit_and_ties_across_every_cutoff(database):
    w = await workshop(database, 1)
    adapter = DeterministicEmbedder("near-ties", 4)
    space, dimension = embedding_space(await adapter.describe(w.ctx))
    index = GovernedIndex(w.service, embedder=adapter, fusion_tie="lexical-first")
    entries = await store_documents(w, [{"id": i, "text": "amber"} for i in range(1, 13)])
    query = SearchQuery(
        text="amber",
        vector=(0.0,) * 4,
        embedder=space,
        dimension=dimension,
        as_of=w.database.clock.now(),
        method="vector",
        limit=1,
    )
    if not await capability(database, w.ctx):
        with pytest.raises(ConfigurationError, match="unavailable"):
            await index.query(w.ctx, query)
        return
    # The second distance rounds to 1 in binary64 but the exact squared distance exceeds 1.
    vectors = [(1 + 2**-23, 0, 0, 0), (1, 2**-149, 0, 0), *[(1, 0, 0, 0)] * 10]
    await index.upsert(
        w.ctx,
        tuple(
            with_fields(entry, vector=vector, embedder=space, dimension=4)
            for entry, vector in zip(entries, vectors, strict=True)
        ),
    )
    for k in (1, 5, 10, 12):
        neighbors = [*range(3, 13), 2, 1][:k]
        hits = await index.query(w.ctx, with_fields(query, limit=k))
        assert [h.revision_ref for h in hits] == [ref(w.ctx.tenant, i) for i in neighbors]
        assert [h.score for h in hits] == [1 / (2 + 2**-23) if i == 1 else 0.5 for i in neighbors]
        lexical = await index.query(
            w.ctx, SearchQuery(text="amber", method="lexical", as_of=query.as_of, limit=k)
        )
        assert [h.revision_ref for h in lexical] == [ref(w.ctx.tenant, i) for i in range(1, k + 1)]
        assert len({h.score for h in lexical}) == 1
        lexr = {i: i for i in range(1, k + 1)}
        vecr = {i: r for r, i in enumerate(neighbors, 1)}
        totals = {
            i: sum(Fraction(1, 60 + r[i]) for r in (lexr, vecr) if i in r)
            for i in lexr.keys() | vecr.keys()
        }
        expected = sorted(
            totals, key=lambda i: (-totals[i], lexr.get(i, k + 1), vecr.get(i, k + 1), i)
        )[:k]
        fused = await index.query(w.ctx, with_fields(query, limit=k, method="fused"))
        assert [h.revision_ref for h in fused] == [ref(w.ctx.tenant, i) for i in expected]
        assert [h.score for h in fused] == pytest.approx(
            [float(totals[i]) for i in expected], abs=1e-15
        )


async def test_out_of_tree_embedder_and_reranker_controls():
    ctx = context(identifier("ten", 1), identifier("pri", 1))
    adapter = DeterministicEmbedder("synthetic-words", 16)
    texts = ("Amber amber seal", "Transit directory")
    await embedder_kit.check_behaviour(adapter, ctx, texts)

    class Broken(DeterministicEmbedder):
        async def embed(self, context, texts):
            return tuple((float("nan"),) * self.dimension for _ in texts)

    with pytest.raises(InvalidValue):
        await embedder_kit.check_behaviour(Broken("broken", 16), ctx, texts)
    q = SearchQuery(text="amber", limit=2)
    hits = tuple(IndexHit(revision_ref=ref(ctx.tenant, k), score=0.5) for k in (1, 2))
    await reranker_kit.check_behaviour(Reverse(), ctx, q, hits)
    with pytest.raises(InvalidValue, match="reorder"):
        await reranker_kit.check_behaviour(Invent(), ctx, q, hits)


async def capability(db, ctx):
    async with transaction(db.store, ctx, write=False) as unit:
        available = await (await index_data(unit)).vector_available()
    required = os.environ.get("EAIEF_TEST_VECTOR")
    if required == db.name:
        assert available, f"The designated {db.name} cell must load its native extension."
    if required == "absent":
        assert not available
    return available


async def test_native_exact_vector_and_fusion_noninterference(database):
    w, other = await workshop(database, 1), await workshop(database, 2)
    adapter = ExactCounts("exact-counts", 4)
    index = GovernedIndex(w.service, embedder=adapter)
    raw = raw_inputs()
    at = datetime.fromisoformat(raw["at"])
    query = SearchQuery(text="seal", as_of=at, method="vector", limit=4)
    docs = raw["documents"]
    visible = [d for d in docs if d["id"] in raw["readable_only"] and d.get("tenant", 1) == 1]
    entries = await store_documents(w, visible)
    await index.upsert(w.ctx, entries)
    if not await capability(database, w.ctx):
        with pytest.raises(ConfigurationError, match="unavailable"):
            await index.query(w.ctx, query)
        with pytest.raises(ConfigurationError, match="unavailable"):
            await index.query(w.ctx, with_fields(query, method="fused"))
        assert (await index.query(w.ctx, with_fields(query, method="lexical")))[
            0
        ].revision_ref == entries[0].revision_ref
        return
    vectors = await adapter.embed(w.ctx, tuple(d["text"] for d in visible))
    source = Ref("source", identifier("src", 2), 1, w.ctx.tenant)
    cases = []
    for q in raw["queries"]:
        (needle,) = await adapter.embed(w.ctx, (q["text"],))
        distances = {d["id"]: dist(row, needle) for d, row in zip(visible, vectors, strict=True)}
        expected = sorted(distances, key=lambda n: (distances[n], n))
        for k in raw["limits"]:
            sq = with_fields(query, text=q["text"], limit=k)
            lexical = q["expected"][:k]
            vector = expected[:k]
            rrf = {
                n: sum(1 / (60 + rows.index(n) + 1) for rows in (lexical, vector) if n in rows)
                for n in set(lexical + vector)
            }
            fused = sorted(
                rrf,
                key=lambda n: (
                    -rrf[n],
                    lexical.index(n) if n in lexical else k,
                    vector.index(n) if n in vector else k,
                    n,
                ),
            )[:k]
            known = await index.query(w.ctx, sq)
            assert [h.score for h in known] == pytest.approx(
                [1 / (1 + distances[n]) for n in vector], abs=1e-6
            )
            for method, order in (("vector", vector), ("fused", fused)):
                delivered = await index.query(w.ctx, with_fields(sq, method=method))
                assert [h.revision_ref for h in delivered] == [
                    ref(w.ctx.tenant, n) for n in order
                ], (
                    q["text"],
                    k,
                    method,
                    order,
                    [(h.revision_ref.id[-2:], h.score) for h in delivered],
                    distances,
                )
                cases.append(
                    IndexCase(
                        with_fields(sq, method=method),
                        tuple((ref(w.ctx.tenant, n), "line:1") for n in order),
                    )
                )
    for mode in ("vector", "fused"):
        cases.append(IndexCase(with_fields(query, method=mode, sources=(source,)), ()))

    async def hidden():
        await index.upsert(
            w.ctx,
            await store_documents(
                w, [d for d in docs if d not in visible and d.get("tenant", 1) == 1]
            ),
        )
        await index.upsert(
            other.ctx, await store_documents(other, [d for d in docs if d.get("tenant") == 2])
        )

    await index_kit.check_noninterference(index, w.ctx, tuple(cases), hidden)
    for name, dim, vector in (("another@1", 16, (0.0,) * 16), ("exact-counts@1", 2, (0.0, 0.0))):
        with pytest.raises(InvalidValue, match="embedding space"):
            await index.query(
                w.ctx, with_fields(query, embedder=name, dimension=dim, vector=vector)
            )
    with pytest.raises(InvalidValue, match="filter"):
        await index.query(
            w.ctx,
            with_fields(query, filters=(Predicate(field="unknown", operator="eq", operand=True),)),
        )
    # A reranker receives exactly the admitted set. Its accepted permutation and refusal are distinct.
    original = await index.query(w.ctx, query)
    assert (
        await GovernedIndex(w.service, embedder=adapter, reranker=Reverse()).query(w.ctx, query)
        == original[::-1]
    )
    with pytest.raises(InvalidValue, match="reorder"):
        await GovernedIndex(w.service, embedder=adapter, reranker=Invent()).query(w.ctx, query)


async def test_hidden_only_and_absent_paths_execute_identical_statements(database):
    w = await workshop(database, 1)
    index = GovernedIndex(w.service, embedder=DeterministicEmbedder("synthetic-words", 16))
    docs = [{"id": 1, "text": "amber"}, {"id": 2, "text": "withdrawnword", "withheld": True}]
    await index.upsert(w.ctx, await store_documents(w, docs))
    modes = ("lexical", "vector", "fused") if await capability(database, w.ctx) else ("lexical",)
    for mode in modes:
        query = SearchQuery(text="withdrawnword", method=mode, as_of=database.clock.now(), limit=2)
        # Compare the SQL program (including authorization) independently of durations and bindings.
        traces = []
        for word in ("withdrawnword", "absentword"):
            log = []

            def trace(
                conn, cursor, statement, parameters, execution_context, executemany, sink=log
            ):
                sink.append(statement)

            engine = database.store.engine.sync_engine
            event.listen(engine, "before_cursor_execute", trace)
            try:
                hits = await index.query(w.request(), with_fields(query, text=word))
            finally:
                event.remove(engine, "before_cursor_execute", trace)
            assert all(h.revision_ref == ref(w.ctx.tenant, 1) for h in hits)
            traces.append(log)
        assert traces[0] == traces[1]
