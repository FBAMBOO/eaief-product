"""Exercise the public Index behaviour kit through each native adapter and governed entry point."""

from dataclasses import asdict
from datetime import datetime
from hashlib import sha256

import pytest
from sqlalchemy import text

from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
)
from eaief.model import IndexEntry, Predicate, SearchQuery
from eaief.ports.testing import IndexCase, index_kit
from eaief.services.retrieval import GovernedIndex
from tests.retrieval.examples import forged_context, raw_inputs, ref, store_documents, workshop

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.contract,
    pytest.mark.ac("WP07-A1"),
    pytest.mark.case("lexical-index-contract"),
]


async def test_lexical_noninterference_with_same_stored_inputs(database):
    raw = raw_inputs()
    w, other = await workshop(database, 1), await workshop(database, 2)
    index = GovernedIndex(w.service)
    entries = raw["documents"]
    visible = [d for d in entries if d.get("tenant", 1) == 1 and d["id"] in raw["readable_only"]]
    await index.upsert(w.request(), await store_documents(w, visible))
    cases = tuple(
        IndexCase(
            SearchQuery(text=q["text"], as_of=datetime.fromisoformat(raw["at"]), limit=k),
            tuple((ref(w.ctx.tenant, n), "line:1") for n in q["expected"][:k]),
        )
        for q in raw["queries"]
        for k in raw["limits"]
    )

    async def add_hidden():
        await index.upsert(
            w.request(),
            await store_documents(
                w, [d for d in entries if d not in visible and d.get("tenant", 1) == 1]
            ),
        )
        await index.upsert(
            other.request(),
            await store_documents(other, [d for d in entries if d.get("tenant") == 2]),
        )

    await index_kit.check_noninterference(index, forged_context(w), cases, add_hidden)
    named = SearchQuery(text="foreign", as_of=database.clock.now(), limit=2)
    assert await index.query(w.ctx, named) == ()
    if database.name == "sqlite":
        async with database.admin.connect() as connection:
            structures = set(
                (
                    await connection.exec_driver_sql(
                        "SELECT name FROM sqlite_master WHERE type = 'table' AND name GLOB 'segment_fts*'"
                    )
                ).scalars()
            )
            assert structures == {
                "segment_fts",
                "segment_fts_data",
                "segment_fts_idx",
                "segment_fts_docsize",
                "segment_fts_config",
            }
            (candidate,) = (
                await connection.execute(
                    text(
                        "SELECT s.tenant FROM segment_fts JOIN index_segments s ON s.segment_id = segment_fts.rowid WHERE segment_fts MATCH :word"
                    ),
                    {"word": "w" + sha256(b"foreign").hexdigest()},
                )
            ).scalars()
            assert candidate == other.ctx.tenant
    foreign = await index.query(
        other.ctx, SearchQuery(text="foreign", as_of=database.clock.now(), limit=2)
    )
    assert [(h.revision_ref, h.locator) for h in foreign] == [(ref(other.ctx.tenant, 1), "line:1")]


async def test_portable_index_scope_filter_and_rebuild_controls(database):
    from eaief.adapters.index.embedding import DeterministicEmbedder
    from eaief.ports.ranking import with_fields
    from tests.contract.test_retrieval_vectors import capability

    first, second = await workshop(database, 1), await workshop(database, 2)
    index = GovernedIndex(first.service, embedder=DeterministicEmbedder("scope-kit", 16))
    (local,) = await store_documents(first, [{"id": 11, "text": "Amber seal manual."}])
    (foreign,) = await store_documents(second, [{"id": 12, "text": "Amber seal memo."}])
    await index.upsert(first.ctx, (local,))
    await index.upsert(second.ctx, (foreign,))
    query = SearchQuery(text="amber seal", as_of=database.clock.now(), limit=2)
    await index_kit.check_scope_and_rebuild(index, first.ctx, second.ctx, query, local)
    if await capability(database, first.ctx):
        await index_kit.check_scope_and_rebuild(
            index, first.ctx, second.ctx, with_fields(query, method="vector"), local
        )


async def test_paused_projection_checks_live_head_and_preserves_visible_sibling(database):
    w = await workshop(database, 1)
    index = GovernedIndex(w.service)
    original = [{"id": 1, "text": "Seal notice."}, {"id": 2, "text": "Seal notice."}]
    entries = await store_documents(w, original)
    await index.upsert(w.ctx, entries)
    at = database.clock.now()
    for history in (False, True):
        query = SearchQuery(text="seal", limit=3, as_of=at, history=history)
        assert [h.revision_ref for h in await index.query(w.ctx, query)] == [
            e.revision_ref for e in entries
        ]
    changed = await store_documents(w, [original[0] | {"revision": 2, "acl": ["closed"]}])
    queries = [SearchQuery(text="seal", limit=3, as_of=at, history=h) for h in (False, True)]
    for caught_up in (False, True):
        if caught_up:
            await index.upsert(w.ctx, changed)
        for query in queries:
            assert [h.revision_ref for h in await index.query(w.ctx, query)] == [
                entries[1].revision_ref
            ]


async def test_history_marks_standing_but_never_restores_a_withdrawal(database):
    raw = raw_inputs()
    w = await workshop(database, 1)
    index = GovernedIndex(w.service)
    entries = await store_documents(w, [d for d in raw["documents"] if d.get("tenant", 1) == 1])
    await index.upsert(w.ctx, entries)
    hits = await index.query(
        w.ctx,
        SearchQuery(text="hidden", limit=12, history=True, as_of=datetime.fromisoformat(raw["at"])),
    )
    assert [(h.revision_ref, h.standing) for h in hits] == [
        (ref(w.ctx.tenant, n), (standing,))
        for n, standing in ((8, "superseded"), (9, "expired"), (10, "revoked"), (12, "superseded"))
    ]


@pytest.mark.parametrize("recorded", [True, False], ids=["deletion-recorded", "head-before-record"])
@pytest.mark.parametrize("method", ["lexical", "vector"])
async def test_rows_of_withdrawn_revisions_take_no_place_in_the_limit(database, method, recorded):
    """261.4 note 2. A projection written before the withdrawal rule keeps rows of revisions a
    deletion followed. They rank above the one readable row and outnumber the limit; none of them
    may use up a place. Controls: the re-admitted revision is found, and an earlier revision of an
    object that was never deleted keeps its place in history."""
    from eaief.model import InformationObject
    from eaief.ports import transaction
    from eaief.ports.index_storage import index_data
    from eaief.ports.source_storage import source_data
    from eaief.services.catalog.witnesses import audience
    from eaief.services.sources.objects import object_head, save_head
    from tests.contract.test_retrieval_vectors import capability
    from tests.requirements.examples import revise

    w = await workshop(database, 1)
    space = {"embedder": "stale-rows@1", "dimension": 2} if method == "vector" else {}
    ask = {"text": "amber", "limit": 2, "as_of": database.clock.now(), "history": True}
    ask |= {"method": method} | space | ({"vector": (1.0, 0.0)} if space else {})
    query = SearchQuery(**ask)
    if space and not await capability(database, w.ctx):
        # A cell without the native extension refuses the method, so it has no limit to share.
        async with transaction(database.store, w.ctx, write=False) as unit:
            view = await audience(unit, w.ctx)
            with pytest.raises(ConfigurationError, match="unavailable"):
                await (await index_data(unit)).vector(view, query)
        return
    near, far = ({"vector": v} if space else {} for v in ((1.0, 0.0), (0.0, 1.0)))
    strong, weak = "amber amber amber amber", "amber lamp"
    # Object 1: four revisions with a strong match, a deletion (5), a re-admission (6) without a
    # match. Object 2: an edit without a deletion, whose earlier revision is a weak match.
    first = await store_documents(w, [{"id": 1, "text": strong, "head_revision": 4}])
    second = await store_documents(w, [{"id": 2, "text": weak, "head_revision": 2}])
    async with transaction(database.store, w.ctx) as unit:
        repository = await unit.repository(InformationObject)
        last = await repository.get(ref(w.ctx.tenant, 1, 4))
        gone = revise(last, revision=5, lifecycle_status="revoked")
        await repository.append(gone, 4)
        await repository.append(revise(last, revision=6), 5)
        sources = await source_data(unit)
        head = await object_head(sources, last.provenance.source, last.provenance.locator)
        await save_head(
            sources,
            last.provenance.source,
            revise(
                head,
                object_ref=asdict(ref(w.ctx.tenant, 1, 6)),
                erased=[5] if recorded else None,
            ),
        )
        data = await index_data(unit)
        generation = (await data.state()).generation
        stale = [
            IndexEntry(**(first[0].model_dump() | {"revision_ref": r} | space | near))
            for r in (ref(w.ctx.tenant, 1, n) for n in (1, 2, 3, 4, 5))
        ]
        last_ref = {"revision_ref": second[0].revision_ref}
        kept = IndexEntry(**(second[0].model_dump() | last_ref | space | far))
        for entry in (*stale, kept):
            await data.put(generation, entry)
    async with transaction(database.store, w.ctx, write=False) as unit:
        view = await audience(unit, w.ctx)
        data = await index_data(unit)
        hits = await (data.vector if space else data.lexical)(view, query)
        listed = await data.candidates(view, query, 2)
    assert [(h.revision_ref, h.standing) for h in hits] == [(kept.revision_ref, ("superseded",))]
    # The pre-retrieval enumeration has the same limit, in the database.
    assert [r for r, _ in listed] == [kept.revision_ref]


async def test_refusals_and_interrupted_rebuild_keep_the_positive_control(database):
    w = await workshop(database, 1)
    index = GovernedIndex(w.service)
    (entry,) = await store_documents(w, [{"id": 1, "text": "Seal amber."}])
    await index.upsert(w.ctx, (entry, entry))
    query = dict(text="amber", limit=1, as_of=database.clock.now())
    positive = await index.query(w.ctx, SearchQuery(**query))
    assert len(positive) == 1 and positive[0].revision_ref == entry.revision_ref
    for extra, error in (
        ({"as_of": None}, InvalidValue),
        ({"vector": (0.5,)}, ConfigurationError),
        (
            {"filters": (Predicate(field="not_registered", operator="eq", operand="x"),)},
            InvalidValue,
        ),
    ):
        with pytest.raises(error):
            await index.query(w.ctx, SearchQuery(**(query | extra)))
    assert await index.query(w.ctx, SearchQuery(**(query | {"text": "!"}))) == ()
    for locator, body in (("line:5", entry.text), ("line:1", "Invented passage.")):
        with pytest.raises(InvalidValue, match="captured"):
            await index.upsert(
                w.ctx,
                (IndexEntry(revision_ref=entry.revision_ref, locator=locator, text=body, acl=()),),
            )
    await index.upsert(
        w.ctx, (IndexEntry(revision_ref=entry.revision_ref, text=entry.text, acl=()),)
    )
    foreign = ref("other", 1)
    with pytest.raises(InvalidValue):
        await index.delete(w.ctx, (foreign,))
    with pytest.raises(MissingRecord):
        await index.upsert(w.ctx, (IndexEntry(revision_ref=foreign, text="amber", acl=()),))

    async def interrupted():
        yield entry
        raise RuntimeError("Stopped synthetic input")

    with pytest.raises(RuntimeError, match="Stopped synthetic input"):
        await index.rebuild(w.ctx, interrupted())
    assert await index.query(w.ctx, SearchQuery(**query)) == positive

    async def complete():
        yield entry

    await index.delete(w.ctx, (entry.revision_ref,))
    assert await index.query(w.ctx, SearchQuery(**query)) == ()
    await index.rebuild(w.ctx, complete())
    assert await index.query(w.ctx, SearchQuery(**query)) == positive
    await w.install()
    with pytest.raises(PolicyDenied):
        await index.query(w.ctx, SearchQuery(**query))


async def test_readers_keep_old_generation_and_concurrent_edit_wins(database):
    w = await workshop(database, 1)
    index = GovernedIndex(w.service)
    old, proposed, concurrent = await store_documents(
        w,
        [
            {"id": 1, "text": "Seal original."},
            {"id": 2, "text": "Seal replacement."},
            {"id": 3, "text": "Seal added."},
        ],
    )
    query = SearchQuery(text="seal", limit=4, as_of=database.clock.now())
    await index.upsert(w.ctx, (old,))

    async def snapshot():
        return [hit.revision_ref for hit in await index.query(w.ctx, query)]

    async def interleaved():
        # Publish a physical staging batch before this reader and the competing mutation.
        for _ in range(32):
            yield proposed
        assert await snapshot() == [old.revision_ref]
        await index.upsert(w.ctx, (concurrent,))
        yield proposed

    with pytest.raises(StorageConflict, match="changed during rebuild"):
        await index.rebuild(w.ctx, interleaved())
    assert await snapshot() == [old.revision_ref, concurrent.revision_ref]

    async def retry():
        yield proposed

    await index.rebuild(w.ctx, retry())
    assert await snapshot() == [proposed.revision_ref]


async def test_native_read_predicate_agrees_with_catalogue_for_generated_audiences(database):
    from dataclasses import replace
    from itertools import product

    from eaief.model import InformationObject
    from eaief.model.object_access import Audience, readable
    from eaief.ports import transaction
    from eaief.ports.index_storage import index_data
    from eaief.services.catalog.witnesses import audience

    w = await workshop(database, 1)
    docs = [
        {"id": 1, "text": "Seal public."},
        {"id": 2, "text": "Seal editors.", "acl": ["editor"]},
        {"id": 3, "text": "Seal personal.", "acl": ["reader"]},
        {"id": 4, "text": "Seal restricted.", "classification": "restricted"},
        {"id": 5, "text": "Seal combined.", "classification": "internal", "acl": ["editor"]},
    ]
    entries = await store_documents(w, docs)
    await GovernedIndex(w.service).upsert(w.ctx, entries)
    query = SearchQuery(text="seal", limit=10, as_of=database.clock.now())
    async with transaction(database.store, w.ctx, write=False) as unit:
        lattice = (await audience(unit, w.ctx)).lattice
        data = await index_data(unit)
        objects = await (await unit.repository(InformationObject)).list()
        for level, owns, editor in product(
            ("public", "internal", "restricted", "unbound", 1), (False, True), (False, True)
        ):
            caller = replace(
                w.ctx,
                principal=w.ctx.principal if owns else "visitor",
                roles=frozenset({"editor"} if editor else ()),
                attributes={"clearance": level},
            )
            view = Audience(caller, lattice)
            oracle = {obj.id for obj in objects if readable(view, obj)}
            expected = set()
            if level in {"public", "internal", "restricted"}:
                expected.add(1)
                if editor:
                    expected.add(2)
                if owns:
                    expected.add(3)
                if level == "restricted":
                    expected.add(4)
                if editor and level in {"internal", "restricted"}:
                    expected.add(5)
            hits = await data.lexical(view, query)
            assert (
                {h.revision_ref.id for h in hits}
                == oracle
                == {ref(w.ctx.tenant, n).id for n in expected}
            )


async def test_domain_inventory_detects_a_projection_write(database):
    from tests.integration.test_type_registry import snapshot

    w = await workshop(database, 1)
    entries = await store_documents(w, [{"id": 1, "text": "Seal amber."}])
    before, _, _ = await snapshot(w)
    await GovernedIndex(w.service).upsert(w.ctx, entries)
    after, _, _ = await snapshot(w)
    assert before.keys() == after.keys()
    assert before["index_segments"][0] == 0 and after["index_segments"][0] == 1
    if database.name == "postgres":
        assert before["index_postings"][0] == 0 and after["index_postings"][0] == 2
    else:
        for name in ("segment_fts", "segment_fts_docsize"):
            assert before[name][0] == 0 and after[name][0] == 1
        assert before["segment_fts_data"] != after["segment_fts_data"]
