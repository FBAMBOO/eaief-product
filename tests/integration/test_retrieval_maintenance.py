"""Replay the same generated changes and frozen query texts through incremental and rebuilt indexes."""

import json
import random
from datetime import timedelta
from pathlib import Path

import pytest

from eaief.adapters.index import LexicalProjection
from eaief.adapters.index.embedding import DeterministicEmbedder
from eaief.adapters.storage.catalogue import SQLCatalogueData
from eaief.kernel.errors import ConfigurationError
from eaief.model import SearchQuery
from eaief.ports import transaction
from eaief.ports.catalogue_storage import catalogue_data
from eaief.ports.index_storage import index_data
from eaief.ports.testing.index import observation
from eaief.services.catalog.witnesses import audience
from eaief.services.retrieval import GovernedIndex
from tests.contract.test_retrieval_vectors import capability
from tests.retrieval.examples import ref, store_documents, workshop

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP07-A5"),
    pytest.mark.case("index-history-replay"),
]


async def position(w):
    async with transaction(w.database.store, w.ctx, False) as unit:
        return await (await index_data(unit)).state()


async def test_notice_boundaries_commit_positions_and_projection_together(database, monkeypatch):
    w = await workshop(database, 1)
    index = GovernedIndex(w.service)
    entries = await store_documents(
        w, [{"id": 1, "text": "Amber list."}, {"id": 2, "text": "Amber log."}], publish=True
    )
    query = SearchQuery(text="amber", limit=2, as_of=database.clock.now())
    prior = await position(w)
    for cls, name in (
        (SQLCatalogueData, "pending"),
        (LexicalProjection, "remove_object"),
        (LexicalProjection, "put"),
        (SQLCatalogueData, "advance"),
        (LexicalProjection, "publish"),
    ):
        original = getattr(cls, name)

        async def interrupt(*args, orig=original, **kwargs):
            await orig(*args, **kwargs)
            raise RuntimeError("interrupted notice batch")

        with monkeypatch.context() as patch:
            patch.setattr(cls, name, interrupt)
            with pytest.raises(RuntimeError, match="interrupted"):
                await index.consume(w.request())
        assert await position(w) == prior
        assert await index.query(w.ctx, query) == ()
        async with transaction(database.store, w.ctx, False) as u:
            assert len(await (await catalogue_data(u)).pending("eaief.retrieval.index", 2)) == 2
    assert await index.consume(w.request(), 1) == 1
    assert [h.revision_ref for h in await index.query(w.ctx, query)] == [entries[0].revision_ref]
    assert await index.consume(w.request()) == 1
    assert await index.consume(w.request()) == 0
    assert (await position(w)).sequence == 2
    assert [h.revision_ref for h in await index.query(w.ctx, query)] == [
        e.revision_ref for e in entries
    ]


async def snapshot_queries(w, index, queries):
    async with transaction(w.database.store, w.ctx, False) as unit:
        view = await audience(unit, w.ctx)
        data = await index_data(unit)
        return [observation(q, await index.method_hits(w.ctx, data, view, q)) for q in queries]


@pytest.mark.parametrize(
    ("embedded", "method"),
    [(False, "lexical"), (True, "lexical"), (True, "vector"), (True, "fused")],
    ids=["lexical-without-embedder", "lexical-with-embedder", "vector", "fused"],
)
async def test_store_only_rebuild_replays_generated_changes_and_every_s1_query(
    database, embedded, method, request
):
    w = await workshop(database, 1)
    native = await capability(database, w.ctx)
    index = GovernedIndex(
        w.service, embedder=DeterministicEmbedder("local-cards", 16) if embedded else None
    )
    at = database.clock.now()
    if method != "lexical" and not native:
        positive = await store_documents(w, [{"id": 2, "text": "Station control."}], publish=True)
        assert await index.consume(w.ctx) == 1
        for rebuilt in (False, True):
            if rebuilt:
                await index.rebuild_from_store(w.ctx)
            with pytest.raises(ConfigurationError, match="unavailable"):
                await index.query(
                    w.ctx, SearchQuery(text="station", as_of=at, limit=1, method=method)
                )
            assert (await index.query(w.ctx, SearchQuery(text="station", as_of=at, limit=1)))[
                0
            ].revision_ref == positive[0].revision_ref
        request.node.user_properties.append(("unavailable_before_and_after_rebuild", method))
        return
    root = Path(__file__).resolve().parents[2]
    raw = json.loads((root / "tests/retrieval/history-cases.json").read_bytes())
    base = {"text": raw["text"]}
    streams = dict(zip((1, 3), raw["histories"], strict=True))
    await store_documents(w, [base | {"id": n} for n in (1, 2, 3)], publish=True)
    assert await index.consume(w.request()) == 3
    sibling = ref(w.ctx.tenant, 2)
    positions = dict.fromkeys(streams, 0)
    rng = random.Random(raw["seed"])
    while ready := [n for n, edits in streams.items() if positions[n] < len(edits)]:
        number = rng.choice(ready)
        edit = streams[number][positions[number]]
        positions[number] += 1
        revision = positions[number] + 1
        (entry,) = await store_documents(
            w, [base | {"id": number, "revision": revision} | edit], publish=True
        )
        in_service = not (
            edit.get("withheld")
            or edit.get("deleted")
            or "acl" in edit
            or "classification" in edit
            or edit.get("state") in ("superseded", "revoked")
        )
        for consumed in (False, True):
            if consumed:
                assert await index.consume(w.request()) == 1
            async with transaction(database.store, w.ctx, False) as unit:
                view = await audience(unit, w.ctx)
                data = await index_data(unit)
                query = SearchQuery(text="station", as_of=at, limit=20, method=method)
                hits = await index.method_hits(w.ctx, data, view, query)
                refs = {h.revision_ref for h in hits}
                assert sibling in refs
                assert {r for r in refs if r.id == entry.revision_ref.id} == (
                    {entry.revision_ref} if consumed and in_service else set()
                )
                if (
                    edit.get("withheld")
                    or edit.get("deleted")
                    or "acl" in edit
                    or "classification" in edit
                ):
                    history = SearchQuery(
                        text="station", as_of=at, limit=64, method=method, history=True
                    )
                    old = await index.method_hits(w.ctx, data, view, history)
                    assert sibling in {h.revision_ref for h in old}
                    assert all(h.revision_ref.id != entry.revision_ref.id for h in old)
                if "until" in edit:
                    expired = SearchQuery(
                        text="station", as_of=at + timedelta(seconds=1), limit=20, method=method
                    )
                    later = await index.method_hits(w.ctx, data, view, expired)
                    assert sibling in {
                        h.revision_ref for h in later
                    } and entry.revision_ref not in {h.revision_ref for h in later}
    # The rebuilt view includes both current replacements and eligible historical revisions.
    await store_documents(
        w,
        [
            base | {"id": n, "revision": positions[n] + 2, "text": raw["replacement"]}
            for n in streams
        ],
        publish=True,
    )
    assert await index.consume(w.request()) == len(streams)
    frozen = json.loads((root / "datasets/s1-retrieval/judgements.json").read_bytes())
    texts = [item["text"] for item in frozen["queries"]]
    assert len(texts) == 122
    generated = raw["queries"]
    queries = [SearchQuery(text=t, limit=4, as_of=at, method=method) for t in texts + generated]
    queries.extend(
        SearchQuery(text=t, limit=20, as_of=at, method=method, history=True) for t in generated
    )
    incremental = await snapshot_queries(w, index, queries)
    prior = await position(w)
    await index.rebuild_from_store(w.request())
    assert await snapshot_queries(w, index, queries) == incremental
    request.node.user_properties.extend(
        [
            ("s1_rebuild_comparisons", len(texts)),
            ("generated_rebuild_comparisons", len(queries) - len(texts)),
        ]
    )
    after = await position(w)
    assert after.generation != prior.generation and after.sequence == prior.sequence
    assert await index.consume(w.request()) == 0


@pytest.mark.postgres
async def test_postings_equal_segment_terms_after_changes_and_rebuild(pg_database, monkeypatch):
    w, other = await workshop(pg_database, 1), await workshop(pg_database, 2)
    index = GovernedIndex(w.service)
    seed = [{"id": 1, "text": "Amber amber log."}, {"id": 2, "text": "Log seal."}]
    local = await store_documents(w, seed)
    foreign = await store_documents(other, [{"id": 1, "text": "Amber foreign card."}])
    await index.upsert(w.ctx, local)
    await index.upsert(other.ctx, foreign)

    async def consistent(world):
        async with transaction(pg_database.store, world.ctx, False) as u:
            con = u.scope.db
            rls = (
                await con.exec_driver_sql(
                    "SELECT row_security_active('index_postings'), row_security_active('index_segments')"
                )
            ).one()
            assert tuple(rls) == (True, True)
            actual = set(
                await con.exec_driver_sql("SELECT tenant,lexeme,segment_id FROM index_postings")
            )
            expected = set(
                await con.exec_driver_sql(
                    "SELECT tenant,unnest(tsvector_to_array(lexemes)),segment_id FROM index_segments"
                )
            )
            assert actual == expected and all(cell[0] == world.ctx.tenant for cell in actual)
            return actual

    native = await consistent(other)
    before = await consistent(w)
    query = SearchQuery(text="foreign", as_of=pg_database.clock.now(), limit=2)
    assert await index.query(w.ctx, query) == ()
    assert (await index.query(other.ctx, query))[0].revision_ref == foreign[0].revision_ref
    # Change the lexeme set using the supported SQL trigger and check exact removals as well as additions.
    async with transaction(pg_database.store, w.ctx) as u:
        await u.scope.db.exec_driver_sql(
            "UPDATE index_segments SET lexemes=to_tsvector('simple','replacement') WHERE locator='line:1'"
        )
    assert await consistent(w) != before
    await index.delete(w.ctx, (local[0].revision_ref,))
    reduced = await consistent(w)
    published = (await position(w)).generation
    original = LexicalProjection.discard

    async def interrupt(self, generation):
        await original(self, generation)
        if generation == published:
            raise RuntimeError("interrupted after swapping the pointer")

    with monkeypatch.context() as patch:
        patch.setattr(LexicalProjection, "discard", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            await index.rebuild_from_store(w.ctx)
    assert await consistent(w) == reduced
    await index.rebuild_from_store(w.ctx)
    assert len(await consistent(w)) == len(before)
    assert await consistent(other) == native
    assert await index.query(w.ctx, query) == ()
    shared = SearchQuery(text="amber", as_of=pg_database.clock.now(), limit=2)
    owned = await index.query(w.ctx, shared)
    assert [h.revision_ref for h in owned] == [local[0].revision_ref]
    await index.delete(other.ctx, (foreign[0].revision_ref,))
    assert await consistent(other) == set()
    assert await index.query(w.ctx, shared) == owned
    await index.upsert(other.ctx, foreign)
    assert await index.query(w.ctx, shared) == owned
    assert (await index.query(other.ctx, shared))[0].revision_ref == foreign[0].revision_ref


@pytest.mark.postgres
async def test_rebuild_restores_corrupted_synthetic_posting_snapshot(pg_database):
    from sqlalchemy import delete, insert, select, text

    from eaief.adapters.index.lexical import lexemes
    from eaief.adapters.storage.schema import retrieval_indexes

    w = await workshop(pg_database, 1)
    other = await workshop(pg_database, 2)
    a, b = GovernedIndex(w.service), GovernedIndex(other.service)
    records = [
        {"id": 1, "text": "Amber public manual."},
        {"id": 2, "text": "Amber public card."},
        {"id": 3, "text": "Amber private record.", "acl": ["closed"]},
        {"id": 4, "text": "Amber withdrawn record.", "withheld": True},
    ]
    entries = await store_documents(w, records)
    foreign = await store_documents(other, [{"id": 1, "text": "Amber foreign card."}])
    await a.upsert(w.ctx, entries)
    await b.upsert(other.ctx, foreign)
    postings, segments = (retrieval_indexes[n] for n in ("index_postings", "index_segments"))

    async def rows(world):
        async with transaction(pg_database.store, world.ctx, False) as unit:
            db = unit.scope.db
            controls = (
                await db.exec_driver_sql(
                    "SELECT row_security_active('index_postings'), row_security_active('index_segments')"
                )
            ).one()
            assert controls == (True, True)
            return dict(
                (await db.execute(select(segments.c.object_id, segments.c.segment_id))).all()
            ), set(await db.execute(select(postings.c.lexeme, postings.c.segment_id)))

    async def result(index, world, term):
        q = SearchQuery(text=term, limit=5, as_of=pg_database.clock.now())
        hits = await index.query(world.ctx, q)
        return [h.revision_ref for h in hits], observation(q, hits)

    _, foreign_control = await result(b, other, "amber")
    _, sibling_control = await result(a, w, "card")
    local_ids, _ = await rows(w)
    foreign_ids, foreign_postings = await rows(other)
    (amber,) = lexemes({"amber"})
    (bogus,) = lexemes({"otherword"})
    # Substitute synthetic derived rows using the disposable database fixture. The client has
    # no SQL maintenance API and receives only the ordinary governed query results below.
    async with pg_database.admin.begin() as operator:
        await operator.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": w.ctx.tenant})
        await operator.execute(
            delete(postings).where(
                postings.c.tenant == w.ctx.tenant,
                postings.c.lexeme == amber,
                postings.c.segment_id == local_ids[entries[0].revision_ref.id],
            )
        )
        await operator.execute(
            insert(postings),
            [
                {"tenant": w.ctx.tenant, "lexeme": token, "segment_id": sid}
                for token, sid in [
                    (bogus, local_ids[entries[2].revision_ref.id]),
                    (bogus, local_ids[entries[3].revision_ref.id]),
                    (amber, foreign_ids[foreign[0].revision_ref.id]),
                ]
            ],
        )

    other_refs, unchanged = await result(b, other, "amber")
    assert other_refs == [foreign[0].revision_ref] and unchanged == foreign_control
    assert (await result(a, w, "card"))[1] == sibling_control
    assert (await result(a, w, "amber"))[0] == [entries[1].revision_ref]
    assert (await result(a, w, "otherword"))[0] == []
    await a.rebuild_from_store(w.ctx)
    assert (await result(a, w, "amber"))[0] == [e.revision_ref for e in entries[:2]]
    assert (await result(b, other, "amber"))[1] == unchanged
    assert (await rows(other))[1] == foreign_postings
    async with transaction(pg_database.store, w.ctx, False) as unit:
        con = unit.scope.db
        expected = set(
            await con.exec_driver_sql(
                "SELECT unnest(tsvector_to_array(lexemes)), segment_id FROM index_segments"
            )
        )
    assert (await rows(w))[1] == expected
