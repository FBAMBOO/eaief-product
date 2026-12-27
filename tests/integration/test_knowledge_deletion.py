"""One deletion path reaches every place that keeps a derived result (229.30, 229.36, #63).

A source object is deleted by request, by a tombstone from its source, or by a tombstone while a
hold preserves it. The test then walks every row of the 229.30 inventory, at once and after a
restart, and keeps the stored bytes (raw) apart from what each product read returns (delivered).
A direct prompt and a call whose package never held the object are the controls.
"""

import json
from copy import deepcopy
from datetime import timedelta

import pytest
from sqlalchemy import inspect, text

from eaief import model as m
from eaief.adapters.models._access import JournalAccess
from eaief.adapters.models.scripted import ScriptedExchanges
from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import EAIEFError, InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import ContextBlock, ModelInputRecord
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.ports.source_storage import source_data
from eaief.services.catalog import Catalogue
from eaief.services.catalog.results import Unknown
from eaief.services.context import ContextService
from eaief.services.knowledge import Holds, Knowledge, KnowledgeUse
from eaief.services.knowledge.records import ref
from eaief.services.policy import Enforcement
from eaief.services.requirements import Requirements
from eaief.services.retrieval import GovernedIndex
from eaief.services.retrieval.plans import Retrieval
from eaief.services.sources import Ingestion, Sources
from eaief.services.sources.objects import object_head
from eaief.services.verification import DeliveryGate, Verification
from tests.acceptance.test_context_projection import command as project
from tests.acceptance.test_retrieval_findings import plan_for
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.catalog.examples import Workshop, finding
from tests.contract.test_model_observation_recovery import EXCHANGE, provider
from tests.contract.test_model_observation_recovery import request as prompt_request
from tests.integration.test_knowledge_ordering import RULES, command
from tests.integration.test_knowledge_tasks import item
from tests.requirements.examples import gate, register, requirement, source, spec
from tests.security.test_provider_transport import Keys, peer
from tests.storage.examples import bind_admin

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-16")]
VALUE = "Brass valve 4471 sealed"
KEPT = "Copper gauge 2208 calibrated"
LOCATOR = "inspection.json"
# The 229.30 inventory, row by row (ruling 231.9). The rows above the package are walked by the
# first test, the package and the rows below it by the second, the model outputs (#63) by the
# third; together they walk every row.
ABOVE = (
    "source settings",
    "source archive",
    "source registry",
    "retrieval index",
    "catalogue",
    "retrieval and requirements",
    "requirements gate",
    "knowledge",
)
BELOW = ("context", "context projections", "verification", "workflow and actions", "receipts")
OUTPUTS = ("model journal", "adapters in memory")
PLACES = (*ABOVE[:7], *BELOW[:2], *OUTPUTS, *BELOW[2:], ABOVE[7])
assert sorted(PLACES) == sorted({*ABOVE, *BELOW, *OUTPUTS}) and len(PLACES) == 15
DELETIONS = ["tombstone", "request", "held"]
# Raw: the tables that keep the bytes after deletion. Revisions, archived blobs, settings history,
# index segments and delivery decisions are immutable records (231.5); nothing reads them back.
STORED = {"delivery_decisions", "index_segments", "revisions", "source_blobs", "source_settings"}
WORKFLOW = ("workflow", "task", "action", "operation")
RECEIPTS = ("audit", "outbox", "security", "receipt", "policy")


async def outcome(call):
    try:
        return await call
    except EAIEFError as error:
        return type(error).__name__


async def holding(w, prefixes=None):
    """Raw: the tables whose rows hold the deleted conclusion, read as the database owner.

    With prefixes, the names of the tables that start with one of them, all of which are scanned.
    """
    found = set()
    needle = VALUE.encode()
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        names = await con.run_sync(lambda c: inspect(c).get_table_names())
        if prefixes is not None:
            return {n for n in names if n.startswith(prefixes)}
        for name in names:
            for row in await con.execute(text(f'SELECT * FROM "{name}"')):
                for value in row:
                    data = value.encode() if isinstance(value, str) else value
                    if isinstance(data, bytes | memoryview) and needle in bytes(data):
                        found.add(name)
    return found


class Racing:
    """A policy engine whose decision returns only after the deletion has committed."""

    def __init__(self, inner, delete):
        self.inner, self.delete = inner, delete

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def enforce(self, *args, **kwargs):
        decision = await self.inner.enforce(*args, **kwargs)
        await self.delete()
        return decision


def direct():
    return prompt_request(classification="restricted")


async def calls(w, t, packages):
    """One context-backed call per package, each answering with its text, and a direct prompt."""
    resource = t.ctx.destinations[t.adapter].resource
    out = []
    async with peer() as (url, _, replies, _):
        model = provider(w, resource, url, Keys())
        model.context_inputs = t.ctx
        for package, answer in (*packages, (None, "A direct prompt answer.")):
            reply = deepcopy(EXCHANGE["response"])
            reply["choices"][0]["message"]["content"] = answer
            replies.append((200, canonical_json(reply)))
            if package is None:
                chunk = await model.complete(w.request(), direct())
            else:
                chunk = await model.complete_context(
                    w.request(), package.task, package.stage, t.adapter, context_ref(package)
                )
            out.append(chunk.observation)
    return out


async def assessed(w, verification, task, observation):
    """Delivered: the text a verifier is handed and the claims an assessment returns, or refusals.

    `t.verify` serves the first walk and the restarted gate's own service the second.
    """

    async def text():
        inspector = verification.context.inspector
        async with inspector.for_assessment(w.request(), task, observation) as (_, given):
            return given.observation.output

    async def claims():
        done = await verification.assess(w.request(), task, observation)
        return [claim.conclusion for claim, _ in done.assessed]

    return await outcome(text()), await outcome(claims())


REFUSED = ("MissingRecord", "MissingRecord")


async def replayed(w, observation):
    """Raw: an in-memory replay deque built from a recorded call (scripted adapter).

    A context-backed call keeps no observed input, so it cannot be loaded into a replay at all;
    only the direct prompt can, and its steps are read back through the journal reader.
    """
    async with transaction(w.database.store, w.ctx, False) as unit:
        seen = await (await unit.repository(m.ModelObservation)).get(observation)
        record = await (await unit.repository(ModelInputRecord)).get(seen.input_record)
    if record.context is not None:
        with pytest.raises(InvalidValue):
            ScriptedExchanges.replay(1, [(direct(), record, seen)])
        return None
    return ScriptedExchanges.replay(1, [(direct(), record, seen)])


async def intact(w, t):
    """A second task whose package draws on another source only: the intact control."""
    gates = t.ctx.requirements
    await source(
        t.catalogue,
        {"calibration": finding(t.s.subjects, KEPT) | {"predicate": "calibration"}},
        t.s.subjects,
        "calibration",
    )
    task = w.target("task", "tsk")
    members = (requirement(w, predicate="calibration", kind=t.catalogue.key.name),)
    await register(w, gates, task, spec(w, kind="Calibration check"), members)
    t.catalogue.later()
    g = gate(w, task)
    assert (await gates.evaluate(w.request(), g)).decision == "ready"
    package = await t.ctx.project(w.request(), project(w, task, g.stage, t.adapter))
    assert [i.text for i in package.items] == [KEPT]
    return package


def restarted(w, t):
    """Fresh policy engine and services over the same store: nothing from process memory."""
    clock = w.database.clock
    engine = Enforcement(w.database.store, clock, lambda: BuiltinEngine(clock))
    sources = Sources(engine, {})
    gates = Requirements(engine, Catalogue(sources))
    context = ContextService(gates, t.ctx.destinations)
    verify = Verification(context, t.verify.formats, t.verify.verifiers, t.verify.policies)
    return engine, sources, gates, context, DeliveryGate(verify)


class Deletion:
    """The source object of the scene, its deletion in one of three ways, and the raw scans."""

    def __init__(self, w, t, deletion):
        self.w, self.t, self.deletion = w, t, deletion
        self.holds = Holds(w.service, maintenance=w.ctx.principal)
        self.hold = None

    async def prepare(self):
        w, t = self.w, self.t
        self.src = t.sources["inspection"]
        async with transaction(w.database.store, w.ctx, False) as unit:
            head = await object_head(await source_data(unit), self.src, LOCATOR)
        self.obj = head.object_ref
        self.first = await t.catalogue.sources.current(w.request(), self.src)
        self.before = await holding(w)
        assert "context_item_texts" in self.before <= STORED | {"context_item_texts"}
        if self.deletion == "held":
            expiry = w.database.clock.now() + timedelta(seconds=10)
            place = command(
                w, w.ctx, m.PlaceHold, target=self.obj, reason="Keep it.", expires_at=expiry
            )
            self.hold = await self.holds.place(w.request(), place)

    async def __call__(self):
        w, t = self.w, self.t
        if self.deletion == "request":
            withdraw = command(w, w.ctx, m.DeleteSourceObject, target=self.obj, reason="Withdraw.")
            assert await self.holds.delete_source(w.request(), withdraw) is not None
        else:
            current = await t.catalogue.sources.configure(
                w.request(), self.first, m.JsonObject({"records": {}}), {}
            )
            await t.catalogue.ingest(current)

    async def raw(self):
        """Raw: the context copy is erased at once, under a hold too; the immutable records keep
        their bytes (231.5) and a hold keeps its preserved copy for the hold path alone."""
        self.after = await holding(self.w)
        held = {"knowledge_preserved_segments"} if self.deletion == "held" else set()
        assert self.after == self.before - {"context_item_texts"} | held

    async def walked(self, walk, rows, expected):
        """Delivered: each row, read through the product at once and after a restart."""
        w, t = self.w, self.t
        services = (w.service, t.catalogue.sources, t.ctx.requirements, t.ctx, t.gate)
        for label, where in (("at once", services), ("after a restart", restarted(w, t))):
            seen = await walk(*where)
            assert tuple(seen) == rows, label
            for place in rows:
                assert seen[place] == expected[place], (label, place)
        return seen

    async def released(self):
        """The hold path alone returns the preserved bytes, until the hold ends."""
        if self.hold is None:
            return
        w = self.w
        preserved = await self.holds.inspect(w.request(), self.hold)
        assert any(VALUE.encode() in body for body in preserved.segments)
        end = command(w, w.ctx, m.ReleaseHold, hold=self.hold, reason="Done.")
        await self.holds.release(w.request(), end)
        assert await holding(w) == self.after - {"knowledge_preserved_segments"}
        assert await outcome(self.holds.inspect(w.request(), self.hold)) == "MissingRecord"

    def record(self, request, seen):
        raw = {"before": sorted(self.before), "after": sorted(self.after)}
        request.node.user_properties.extend(
            [
                ("raw", json.dumps(raw)),
                ("delivered", json.dumps({k: repr(v)[:120] for k, v in seen.items()})),
            ]
        )


@pytest.mark.case("source-deletion-reaches-every-derived-place")
@pytest.mark.parametrize("deletion", DELETIONS)
async def test_a_deleted_source_object_leaves_every_source_side_place(world, deletion, request):
    """The rows above the package, tested as they stand (231.9), and the knowledge service."""
    w = world
    t = await scene(w, value=VALUE)
    case, active = await item(w, t.task)
    assert VALUE not in (await case.service.read(w.request(), ref(active))).model_dump_json()
    index = GovernedIndex(w.service)
    await index.consume(w.request())
    gone = Deletion(w, t, deletion)
    await gone.prepare()
    retrieval = Retrieval(index, sources=t.catalogue.sources)
    [hit] = await retrieval.execute(w.ctx, plan_for(w, (gone.src,), "Brass", ("lexical",)))
    assert hit.object_ref == gone.obj
    stored = Ref("other_registered", hit.id, 1, w.ctx.tenant)
    snapshot = (await Ingestion(t.catalogue.sources).run(w.request(), gone.first)).snapshot
    await gone()
    await gone.raw()

    async def walk(engine, sources, gates, context, delivery):
        src, now = gone.src, w.database.clock.now()
        live = await sources.current(w.request(), src)
        page = await outcome(sources.discover(w.request(), live, snapshot, None, 10))
        registered = (await sources.read(w.request(), live)).configuration.unpack()["records"]
        retrieval = Retrieval(GovernedIndex(engine), sources=sources)
        searched = await retrieval.execute(w.ctx, plan_for(w, (src,), "Brass", ("lexical",)))
        read = await outcome(Knowledge(engine, RULES).read(w.request(), ref(active)))
        return {
            "source settings": LOCATOR in registered,
            "source archive": (
                await outcome(sources.fetch(w.request(), live, snapshot, LOCATOR)),
                page if isinstance(page, str) else [r.locator for r in page.records],
            ),
            "source registry": await outcome(Ingestion(sources).read(w.request(), src, LOCATOR)),
            "retrieval index": [r.outcome for r in searched if r.object_ref is not None],
            "catalogue": await gates.catalogue.resolve(
                w.request(), tuple(t.s.subjects), "inspection", now, now
            ),
            "retrieval and requirements": await outcome(
                retrieval.read_result(w.ctx, stored, as_of=now)
            ),
            "requirements gate": (await gates.evaluate(w.request(), gate(w, t.task))).decision,
            # A task is served no item that rests on the object; a reviewer reads references only.
            "knowledge": (
                await outcome(
                    KnowledgeUse(engine, RULES).use(w.request(), t.task, active.scope, "x")
                ),
                read if isinstance(read, str) else VALUE in read.model_dump_json(),
            ),
        }

    expected = {
        "source settings": False,
        "source archive": ("MissingRecord", []),
        "source registry": "MissingRecord",
        "retrieval index": [],
        # 229.36: no record at once, not only after the next derivation pass.
        "catalogue": Unknown(reason="no_record"),
        "retrieval and requirements": "MissingRecord",
        "requirements gate": "blocked",
        "knowledge": (None, False),
    }
    seen = await gone.walked(walk, ABOVE, expected)
    await gone.released()
    gates = t.ctx.requirements
    assert (await gates.evaluate(w.request(), gate(w, t.task))).decision == "blocked"
    gone.record(request, seen)


@pytest.mark.case("source-deletion-reaches-every-derived-place")
@pytest.mark.parametrize("deletion", DELETIONS)
async def test_a_deleted_source_object_leaves_every_derived_result(world, deletion, request):
    """The package and the rows below it: context, projections, delivery, workflow, receipts."""
    w = world
    t = await scene(w, value=VALUE)
    said, _ = await calls(w, t, [(t.package, raw(part(t, value=VALUE)))])
    version, row, _, _ = await publish(t, release(t, said))
    assert row.disposition == "released"
    async with transaction(w.database.store, w.ctx, False) as unit:
        record = (await (await unit.repository(m.ModelObservation)).get(said)).input_record
    gone = Deletion(w, t, deletion)
    await gone.prepare()
    await gone()
    await gone.raw()
    workflow, receipts = await holding(w, WORKFLOW), await holding(w, RECEIPTS)

    async def walk(engine, sources, gates, context, delivery):
        view = await context.reopen(w.request(), t.task, context_ref(t.package))
        replay = await context.project(w.request(), project(w, t.task, t.package.stage, t.adapter))
        reproduced = await context.reproduce(w.request(), t.task, record)
        delivered = await delivery.reader.read(w.request(), t.task, version, raw=True)
        return {
            "context": (view.verification, reproduced.state, reproduced.wire),
            "context projections": isinstance(replay, ContextBlock)
            or gone.obj not in {i.object_ref for i in replay.items},
            "verification": (delivered.delivered_answer, delivered.raw_answer),
            # The workflow, action and receipt records keep references and digests only: the raw
            # scan finds the bytes in none of their tables, and each payload is read back through
            # the journal and delivery readers.
            "workflow and actions": bool(workflow) and not gone.after & workflow,
            "receipts": bool(receipts) and not gone.after & receipts,
        }

    expected = {
        "context": ("not verifiable: erased item", "erased", None),
        "context projections": True,
        "verification": (None, None),
        "workflow and actions": True,
        "receipts": True,
    }
    seen = await gone.walked(walk, BELOW, expected)
    await gone.released()
    gone.record(request, seen)


@pytest.mark.case("source-deletion-reaches-every-derived-place")
@pytest.mark.parametrize("deletion", DELETIONS)
async def test_a_deleted_source_object_leaves_no_model_output_readable(world, deletion, request):
    """#63: every output of a call whose package held the object is refused whole, for every
    reader and in replay, at once and after a restart; an intact package and a direct prompt
    stay readable byte for byte."""
    w = world
    t = await scene(w, value=VALUE)
    [entry] = t.package.items
    assert entry.text == VALUE
    kept = await intact(w, t)
    # The original #63 case: one output repeats the deleted source, one is the released answer.
    answer = raw(part(t, value=VALUE))
    said, repeated, control, prompt = await calls(
        w, t, [(t.package, answer), (t.package, VALUE), (kept, KEPT)]
    )
    resource = t.ctx.destinations[t.adapter].resource
    journal = JournalAccess(w.database.store, w.service, resource)
    outputs = (said, repeated, control, prompt)
    observed = [await journal.read_observation(w.request(), o.id) for o in outputs]
    assert [o.output for o in observed[1:]] == [VALUE, KEPT, "A direct prompt answer."]
    assert [await replayed(w, o) for o in (said, repeated, control)] == [None] * 3
    gone = Deletion(w, t, deletion)
    await gone.prepare()
    # The deletion commits while a reader of the repeated output waits for its policy decision:
    # the reader checked the lineage before, and must check it again before it returns.
    racing = JournalAccess(w.database.store, Racing(w.service, gone), resource)
    assert await outcome(racing.read_observation(w.request(), repeated.id)) == "MissingRecord"
    await gone.raw()

    async def walk(engine, sources, gates, context, delivery):
        journal = JournalAccess(w.database.store, engine, resource)
        exchanges = await replayed(w, prompt)
        return {
            "model journal": [
                await outcome(journal.read_observation(w.request(), o.id)) for o in outputs
            ],
            "adapters in memory": [
                s.unpack().get("text")
                for s in await exchanges.steps_for(direct(), w.request(), journal)
            ],
        }

    expected = {
        # Both outputs of the erased package are refused whole; the call whose package never
        # held the object and the direct prompt stay readable byte for byte.
        "model journal": ["MissingRecord", "MissingRecord", *observed[2:]],
        "adapters in memory": ["A direct prompt answer."],
    }
    seen = await gone.walked(walk, OUTPUTS, expected)
    kept_view = await t.ctx.reopen(w.request(), kept.task, context_ref(kept))
    assert kept_view.verification == "verified"
    await gone.released()
    # A hold kept the bytes for the hold path; the output stays refused once it ends.
    assert await outcome(journal.read_observation(w.request(), repeated.id)) == "MissingRecord"
    gone.record(request, seen)


@pytest.mark.case("source-deletion-reaches-every-derived-place")
@pytest.mark.parametrize("deletion", DELETIONS)
async def test_a_deleted_source_object_leaves_no_answer_to_assess(world, deletion, request):
    """261.4 (c): an assessment reads a stored answer and its claims. Both reads refuse every
    output of the erased package, at once and after a restart; the intact package's stays."""
    w = world
    t = await scene(w, value=VALUE)
    kept = await intact(w, t)
    answer = raw(part(t, value=VALUE))
    said, repeated, control, _ = await calls(
        w, t, [(t.package, answer), (t.package, VALUE), (kept, KEPT)]
    )
    owners = ((t.task, said), (t.task, repeated), (kept.task, control))
    before = [await assessed(w, t.verify, *o) for o in owners]
    assert [text for text, _ in before] == [answer, VALUE, KEPT]
    assert all(claims for _, claims in before)
    gone = Deletion(w, t, deletion)
    await gone.prepare()
    await gone()
    await gone.raw()

    async def walk(engine, sources, gates, context, delivery):
        return {"assessment": [await assessed(w, delivery.verification, *o) for o in owners]}

    expected = {"assessment": [REFUSED, REFUSED, before[2]]}
    seen = await gone.walked(walk, ("assessment",), expected)
    await gone.released()
    gone.record(request, seen)


REOPENED = "Brass valve 4471 reopened"


async def readmit(w, t, gone, value):
    """The source carries the locator again with new bytes; the catalogue derives it again."""
    current = await t.catalogue.sources.current(w.request(), gone.src)
    record = finding(t.s.subjects, value) | {"predicate": "inspection"}
    current = await t.catalogue.sources.configure(
        w.request(), current, Workshop.configuration({"inspection": record}), {}
    )
    await t.catalogue.ingest(current)
    # One notice per object per batch: the withdrawal, then the re-admission.
    while await t.catalogue.derive(current):
        pass
    t.catalogue.later()
    return current


async def history_reads(w, t, index, text, *sources):
    """Delivered: the governed index with history and retrieval with history, both over the
    projection as it stands, then the index again after a rebuild from the store; each as the
    revisions (and standings) of the scene's object."""
    q = m.SearchQuery(text=text, limit=50, as_of=w.database.clock.now(), history=True)
    retrieval = Retrieval(index, sources=t.catalogue.sources)
    plan = plan_for(w, sources, text, ("lexical",), history=True, limit=10)
    out = [sorted((h.revision_ref.revision, h.standing) for h in await index.query(w.ctx, q))]
    found = await retrieval.execute(w.ctx, plan)
    out.append(sorted(r.object_ref.revision for r in found if r.object_ref is not None))
    await index.rebuild_from_store(w.request())
    out.append(sorted((h.revision_ref.revision, h.standing) for h in await index.query(w.ctx, q)))
    return out


async def projected(w, index, identifier):
    """Raw: the revisions of one object that the index projection holds, read past the guard."""
    from eaief.ports.index_storage import index_data
    from eaief.services.catalog.witnesses import audience

    async with transaction(w.database.store, w.ctx, False) as unit:
        view = await audience(unit, w.ctx)
        q = m.SearchQuery(text="4471", limit=50, as_of=w.database.clock.now(), history=True)
        hits = await index.method_hits(w.ctx, await index_data(unit), view, q)
    return sorted({h.revision_ref.revision for h in hits if h.revision_ref.id == identifier})


async def cited(w, reference, *sources):
    """Delivered: the citation check every stored retrieval result and witness read passes."""
    from eaief.services.catalog.witnesses import audience
    from eaief.services.retrieval.citations import current_object

    async with transaction(w.database.store, w.ctx, False) as unit:
        view = await audience(unit, w.ctx)
        call = current_object(unit, view, reference, sources, True, w.database.clock.now())
        got = await outcome(call)
    return got if isinstance(got, str) else (got[0].revision, got[1])


async def segment(w, item):
    """Delivered: the stored segment read that context replay and embedding search redeem."""
    from eaief.services.retrieval.embedding import read_embedding_segments

    part = m.EmbeddingSegment.model_validate_json(item.citation)
    async with transaction(w.database.store, w.ctx, False) as unit:
        got = await read_embedding_segments(unit, w.ctx, (part,))
    return [g.text if g else None for g in got]


async def redeemed(w, evidence):
    """Delivered: the witness read every catalogue consumer uses, and the context selection read
    of the same witness, as the bound object's revision and the redeemed texts."""
    from eaief.services.catalog.witnesses import audience, bound_witness
    from eaief.services.retrieval.citations import evidence_segments

    now = w.database.clock.now()
    out = []
    for read in ("bound", "segments"):
        try:
            async with transaction(w.database.store, w.ctx, False) as unit:
                if read == "bound":
                    view = await audience(unit, w.ctx)
                    out.append((await bound_witness(unit, view, evidence, now)).obj.revision)
                else:
                    got = await evidence_segments(unit, w.ctx, evidence, now, now)
                    out.append([i.text for i in got.items])
        except EAIEFError as error:
            out.append(type(error).__name__)
    return out


@pytest.mark.case("source-deletion-reaches-every-derived-place")
@pytest.mark.parametrize("deletion", ["tombstone", "request"])
async def test_a_readmitted_locator_brings_back_nothing_of_the_deleted_revision(
    world, deletion, request
):
    """245.4.1, finding A: after a deletion and a re-admission at the same locator, the index with
    history, the context selection read and a package built afterwards follow the rule fetch
    applies (239.3): nothing of the deleted revision, or of its withdrawal copy, comes back."""
    w = world
    t = await scene(w, value=VALUE)
    [old] = t.package.items
    index = GovernedIndex(w.service)
    await index.consume(w.request())
    gone = Deletion(w, t, deletion)
    await gone.prepare()
    await gone()
    src = await readmit(w, t, gone, REOPENED)
    while await index.consume(w.request()):
        pass
    async with transaction(w.database.store, w.ctx, False) as unit:
        stored = await (await unit.repository(m.InformationObject)).history(gone.obj.id)
    # Raw: the deleted revision and its withdrawal copy keep the deleted bytes (231.5).
    kept = [o.revision for o in stored if VALUE in json.dumps(o.payload.content.unpack())]
    assert [o.lifecycle_status for o in stored] == ["raw", "revoked", "raw"] and kept == [1, 2]
    # Raw: the projection keeps rows of the re-admitted revision only, no withdrawal copy.
    assert await projected(w, index, gone.obj.id) == [3]
    # Delivered: only the re-admitted revision is found, by its old or its new words.
    assert await history_reads(w, t, index, "4471", gone.first, src) == [[(3, ())], [3], [(3, ())]]
    assert await history_reads(w, t, index, "sealed", gone.first, src) == [[], [], []]
    assert await redeemed(w, old.evidence) == ["MissingRecord", "MissingRecord"]
    assert await segment(w, old) == [None]
    first = (gone.first, src)
    assert await cited(w, old.object_ref, *first) == "MissingRecord"
    withdrawal = Ref("information", gone.obj.id, 2, w.ctx.tenant)
    assert await cited(w, withdrawal, *first) == "MissingRecord"
    # A projection row written before this rule (or by any other writer) is not served either.
    stale = m.IndexEntry(
        revision_ref=old.object_ref, text=VALUE, acl=(), locator="json:/conclusion"
    )
    await index.upsert(w.request(), (stale,))
    assert await history_reads(w, t, index, "sealed", gone.first, src) == [[], [], []]
    # Delivered end to end: a package built after the re-admission carries the new text only.
    gates = t.ctx.requirements
    g = gate(w, t.task)
    assert (await gates.evaluate(w.request(), g)).decision == "ready"
    package = await t.ctx.project(w.request(), project(w, t.task, g.stage, t.adapter))
    assert [(i.text, i.object_ref.revision) for i in package.items] == [(REOPENED, 3)]
    assert VALUE not in package.model_dump_json()
    [new] = package.items
    assert await redeemed(w, new.evidence) == [3, [REOPENED]]
    assert await cited(w, new.object_ref, *first) == (3, ())
    request.node.user_properties.append(("raw", json.dumps({"kept": kept})))


@pytest.mark.case("source-deletion-reaches-every-derived-place")
async def test_an_earlier_revision_of_a_never_deleted_object_stays_readable_in_history(world):
    """245.4.1 control: a change without a deletion keeps the earlier revision in history."""
    w = world
    t = await scene(w, value=VALUE)
    [old] = t.package.items
    index = GovernedIndex(w.service)
    await index.consume(w.request())
    gone = Deletion(w, t, "tombstone")
    await gone.prepare()
    src = await readmit(w, t, gone, REOPENED)
    while await index.consume(w.request()):
        pass
    hits = await history_reads(w, t, index, "sealed", gone.first, src)
    assert hits[0] == hits[2] == [(1, ("superseded",))]
    assert await redeemed(w, old.evidence) == [1, [VALUE]]
    assert await cited(w, old.object_ref, gone.first, src) == (1, ("superseded",))
    assert await segment(w, old) == [VALUE]
