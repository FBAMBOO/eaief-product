"""A copy put back from an earlier state serves nothing that was stopped since (229.40, 231.10).

The copies that can be put back or rebuilt: the retrieval index with its vectors, the catalogue's
postings and progress, the latest gate, and the stored package requests and comparisons.
Each is taken before a source object is deleted and a knowledge item is revoked, and written back
afterwards as the database owner would. The denials themselves (object heads, transitions, stops,
notices) and every immutable record are no copies: they stay as they are. A knowledge slot is no
copy either but the head of its series (314.5). It is put back here all the same, to show that
nothing stopped is served from it.
"""

from dataclasses import replace

import pytest
from sqlalchemy import and_, delete, insert, select, true

from eaief import model as m
from eaief.adapters.index.embedding import DeterministicEmbedder
from eaief.adapters.storage.schema import metadata
from eaief.kernel.errors import EAIEFError
from eaief.model.context_address import context_ref
from eaief.services.catalog.results import Unknown
from eaief.services.knowledge import KnowledgeUse
from eaief.services.retrieval import GovernedIndex
from tests.acceptance.test_context_projection import command as project
from tests.acceptance.test_verification_delivery import scene
from tests.catalog.examples import finding
from tests.contract.test_retrieval_vectors import capability
from tests.integration.test_knowledge_deletion import Deletion, restarted
from tests.integration.test_knowledge_ordering import RULES
from tests.integration.test_knowledge_tasks import revoke
from tests.requirements.examples import gate, register, requirement, source, spec
from tests.storage.examples import bind_admin
from tests.workflow.active_knowledge import in_use
from tests.workflow.examples import rows as records

pytestmark = [pytest.mark.acceptance, pytest.mark.anyio, pytest.mark.ac("AC-16")]
VALUE, KEPT = "Brass valve 4471 sealed", "Copper gauge 2208 calibrated"
OTHER, LAMP = ("Gauge", "Bench"), ("Lamp", "Shelf")

CURSOR = "eaief.retrieval.index"


def rows(name, when=None):
    table = metadata.tables[name]
    return table, true() if when is None else when(table.c)


def state(*namespaces):
    return rows("security_state", lambda c: c.namespace.in_(namespaces))


# The rows of each copy, with the progress of the consumer that fills it. The full-text index and
# the postings follow index_segments by triggers.
COPIES = {
    "index": (
        rows("index_segments"),
        rows("index_positions"),
        rows("catalogue_positions", lambda c: c.binding == CURSOR),
    ),
    "catalogue": (
        rows("catalogue_bindings"),
        rows("catalogue_evidence"),
        rows("catalogue_positions", lambda c: c.binding != CURSOR),
        rows("catalogue_records"),
        rows("catalogue_clock"),
        state("catalogue-index"),
    ),
    "gate": (state("gate-latest", "gate-report", "requirement-request"),),
    "comparison": (state("context-comparison", "context-diff-details"),),
    "request": (state("context-request", "context-request-id"),),
}
SLOTS = {"slot": (rows("knowledge_active"),)}
PUT_BACK = COPIES | SLOTS
# Every case puts all of it back, in this order. The reads are shared out to keep each case short.
READ = {
    "sources": ("index", "catalogue", "gate"),
    "results": ("comparison", "request", "slot"),
}
assert tuple(copy for part in READ.values() for copy in part) == tuple(PUT_BACK)


async def taken(w):
    """Every row of every copy and of the slots, read as the database owner."""
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        saved = {}
        for copy, parts in PUT_BACK.items():
            saved[copy] = []
            for table, own in parts:
                mine = and_(table.c.tenant == w.ctx.tenant, own)
                found = [dict(r._mapping) for r in await con.execute(select(table).where(mine))]
                saved[copy].append((table, mine, found))
        return saved


async def put_back(w, saved):
    """Replace what a copy holds now by what it held when it was taken."""
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        for table, own, rows in saved:
            await con.execute(delete(table).where(own))
            if rows:
                await con.execute(insert(table), rows)


async def held(w, obj):
    """The copies' tables with a row about the object that says it is current."""
    found = set()
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        for name in ("index_segments", "catalogue_evidence"):
            c = metadata.tables[name].c
            live = [c.superseded_at.is_(None)] if "superseded_at" in c else []
            query = select(c.tenant).where(c.tenant == w.ctx.tenant, c.object_id == obj.id, *live)
            if (await con.execute(query)).first() is not None:
                found.add(name)
    return found


async def closings(w):
    """The closing revision of every closed witness, by identifier."""
    return {x.id: x.digest for x in await records(w, m.Evidence) if x.validity.superseded_at}


async def outcome(call):
    try:
        return await call
    except EAIEFError as error:
        return type(error).__name__


async def control(w, t):
    """A task, its package and an item on a source that nothing happens to."""
    gates, task = t.ctx.requirements, w.target("task", "tsk")
    records = {"calibration": finding(OTHER, KEPT)}
    await source(t.catalogue, records, OTHER)
    left, right = OTHER
    kind = t.catalogue.key.name
    members = (requirement(w, left=left, right=right, kind=kind),)
    await register(w, gates, task, spec(w, "Calibration check", left=left, right=right), members)
    t.catalogue.later()
    g = gate(w, task)
    assert (await gates.evaluate(w.request(), g)).decision == "ready"
    return await t.ctx.project(w.request(), project(w, task, g.stage, t.adapter))


class Reads:
    """What each copy serves about the stopped side and about the untouched one."""

    def __init__(self, w, t, pairs, asked, items, embedder):
        self.w, self.t, self.pairs, self.asked = w, t, pairs, asked
        self.items, self.embedder = items, embedder

    async def index(self, engine, sources, gates, context, delivery):
        served = GovernedIndex(engine, embedder=self.embedder)
        out = []
        for word in ("Brass", "Copper"):
            found = set()
            for method in ("lexical", "vector") if self.embedder else ("lexical",):
                query = m.SearchQuery(
                    text=word,
                    limit=20,
                    as_of=self.w.database.clock.now(),
                    history=True,
                    method=method,
                )
                for hit in await served.query(self.w.request(), query):
                    found.add(hit.revision_ref.id)
            out.append(found)
        return out

    async def catalogue(self, engine, sources, gates, context, delivery):
        now = self.w.database.clock.now()
        return [
            await gates.catalogue.resolve(self.w.request(), subjects, "inspection", now, now)
            for subjects in (tuple(self.t.s.subjects), OTHER)
        ]

    async def gate(self, engine, sources, gates, context, delivery):
        """A package is projected on the stored gate; nothing evaluates the gate again."""
        return [
            await context.project(
                self.w.request(), project(self.w, first.task, first.stage, self.t.adapter)
            )
            for first, _ in self.pairs
        ]

    async def comparison(self, engine, sources, gates, context, delivery):
        return [
            await context.diff(self.w.request(), a.task, context_ref(a), context_ref(b))
            for a, b in self.pairs
        ]

    async def request(self, engine, sources, gates, context, delivery):
        """The same request again: its stored outcome is redeemed, no package is built."""
        return [await outcome(context.project(ctx, cmd)) for ctx, cmd in self.asked]

    async def slot(self, engine, sources, gates, context, delivery):
        use, out = KnowledgeUse(engine, RULES), []
        for row in self.items:
            call = use.use(self.w.request(), self.pairs[1][0].task, row.scope, row.series)
            out.append(await outcome(call))
        return out

    def withheld(self, copy, seen, gone, kept):
        if copy == "index":
            brass, copper = seen
            assert gone.id not in brass | copper and kept.id in copper
        elif copy == "catalogue":
            assert seen[0] == Unknown(reason="no_record") and seen[1].kind == "fact"
        elif copy == "gate":
            assert isinstance(seen[0], m.ContextBlock) and seen[0].reason == "stale"
            assert [i.text for i in seen[1].items] == [KEPT]
        elif copy == "comparison":
            assert VALUE not in repr(seen[0]) and KEPT in repr(seen[1])
        elif copy == "request":
            assert seen == ["MissingRecord", self.pairs[1][1]]
        else:
            stranded, revoked, standing = seen
            assert stranded == "UseRefused" and revoked in ("UseRefused", None)
            assert standing.item == self.items[2]


async def ready(w, name):
    """The stopped source of a scene, ready to be deleted, and its verified package."""
    t = await scene(w, value=VALUE)
    gone = Deletion(w, t, name)
    await gone.prepare()
    return t, gone


@pytest.mark.case("copy-restored-after-a-stop")
@pytest.mark.parametrize("part", list(READ))
async def test_a_copy_put_back_serves_nothing_that_was_stopped_since(world, part):
    """Raw: the rows about the deleted object are in the copy again. Delivered: each read refuses
    it, through an engine that was warm before the stop and through a fresh one, and serves the
    untouched side. Control: before the stop every read serves both sides."""
    w = world
    t, gone = await ready(w, "request")
    kept = await control(w, t)
    # A second version of each package, so that a stored comparison exists.
    wider = replace(t.ctx.destinations[t.adapter], budget=m.ContextBudget(maximum=64000))
    t.ctx.destinations[t.adapter] = wider
    pairs, asked = [], []
    for first in (t.package, kept):
        asked.append((w.request(), project(w, first.task, first.stage, t.adapter)))
        newer = await t.ctx.project(*asked[-1])
        assert context_ref(newer) != context_ref(first)
        pairs.append((first, newer))
    _, stranded = await in_use(w, t.task, "stranded", subjects=t.s.subjects)
    case, revoked = await in_use(w, t.task, "revoked", subjects=OTHER)
    untouched, standing = await in_use(w, kept.task, "standing", subjects=OTHER)
    able = await capability(w.database, w.ctx)
    embedder = DeterministicEmbedder("copies", 16) if able else None
    await GovernedIndex(w.service, embedder=embedder).consume(w.request())
    items, warm = (stranded, revoked, standing), restarted(w, t)
    reads = Reads(w, t, pairs, asked, items, embedder)
    for copy in READ[part]:
        seen = await getattr(reads, copy)(*warm)
        with pytest.raises(AssertionError):
            reads.withheld(copy, seen, gone.obj, untouched.obj)
    saved = await taken(w)

    await gone()
    await revoke(w, case, revoked)
    for copy in PUT_BACK:
        await put_back(w, saved[copy])
        if copy not in READ[part]:
            continue
        for services in (warm, restarted(w, t)):
            seen = await getattr(reads, copy)(*services)
            reads.withheld(copy, seen, gone.obj, untouched.obj)
    assert await held(w, gone.obj) == {"index_segments", "catalogue_evidence"}


@pytest.mark.case("copy-restored-after-a-stop")
async def test_maintenance_brings_a_copy_put_back_up_to_date(world):
    """The index and the catalogue come back with the progress they had. Maintenance replays every
    change since: the deleted object leaves both, and a finding that is newer than the copy is
    served from both. A witness that was closed keeps its one closing revision."""
    w = world
    t, gone = await ready(w, "tombstone")
    index = GovernedIndex(w.service)
    lamp = await source(t.catalogue, {"lamp": finding(LAMP, "Silver lamp")}, LAMP)

    async def maintain():
        """Each consumer until nothing is due: a pass takes one change of an object at a time."""
        while await index.consume(w.request()):
            pass
        for name in (gone.src, lamp):
            live = await t.catalogue.sources.current(w.request(), name)
            while await t.catalogue.derive(live):
                t.catalogue.later()

    async def lamps():
        """The current finding, as the index and the catalogue give it."""
        now = w.database.clock.now()
        query = m.SearchQuery(text="lamp", limit=5, as_of=now, method="lexical")
        hits = await index.query(w.request(), query)
        found = await t.catalogue.resolve(LAMP, "inspection", now, now)
        return {h.revision_ref.revision for h in hits}, getattr(found, "value", found)

    t.catalogue.later()
    await maintain()
    assert await lamps() == ({1}, "Silver lamp")
    saved = await taken(w)

    await gone()
    live = await t.catalogue.sources.current(w.request(), lamp)
    body = t.catalogue.configuration({"lamp": finding(LAMP, "Golden lamp")})
    await t.catalogue.ingest(await t.catalogue.sources.configure(w.request(), live, body, {}))
    t.catalogue.later()
    await maintain()
    assert not await held(w, gone.obj) and await lamps() == ({2}, "Golden lamp")
    closed = await closings(w)
    for copy in ("index", "catalogue"):
        await put_back(w, saved[copy])
    assert await held(w, gone.obj) == {"index_segments", "catalogue_evidence"}
    await maintain()
    assert not await held(w, gone.obj) and await lamps() == ({2}, "Golden lamp")
    assert closed and closed.items() <= (await closings(w)).items()
