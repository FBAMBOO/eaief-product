"""The stored comparison accounts for every old and new position exactly once."""

from dataclasses import asdict, replace
from importlib.metadata import EntryPoint

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from eaief.kernel import plugins
from eaief.kernel.refs import Ref
from eaief.model import Requirement, RequirementProfile
from eaief.model.context import StrategyVersion
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.ports.context_storage import StoredSegment, context_data
from eaief.ports.source_manifest import byte_address
from eaief.services.context.differences import classify, disclose, read_changes
from eaief.services.context.strategies import ORDER, DefaultOrder, Strategies
from eaief.services.requirements.store import reference
from tests.acceptance.test_context_lifecycle import build_s1
from tests.acceptance.test_context_planning import Prefix
from tests.acceptance.test_context_projection import command
from tests.acceptance.test_context_rendering import item
from tests.oracles.context_versions import positions
from tests.requirements.examples import revise
from tests.retrieval.examples import identifier

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08")]
LABELS = ("retention", "revision", "text", "shorten-again", "invalidation", "removal", "addition")
PREFIX = StrategyVersion(name="workshop-prefix", version="1")


def prefix_factory(config):
    return Prefix()


prefix_factory.manifest = plugins.PluginManifest(
    name=PREFIX.name,
    version=PREFIX.version,
    port="ContextCompression",
    capabilities=("deterministic",),
    configuration_schema={"type": "object", "additionalProperties": False},
)


def compare(labels, left, right, old_pins=frozenset(), new_pins=frozenset()):
    def cited_text(n, revision):
        return f"Recorded finding {n}, edition {revision}."

    def segment(n, *, newer):
        label = labels[n]
        revision = 2 if newer and label == "revision" else 1
        text = cited_text(n, revision)
        pins = new_pins if newer else old_pins
        value = item(text, n + 1, pin=n in pins or label == "invalidation")
        # More than one segment can share a single evidence revision.
        ref = Ref("evidence", identifier("evd", 1 + n // 3), revision, value.evidence.tenant)
        obj = Ref("information", identifier("obj", 1 + n // 3), revision, ref.tenant)
        value = type(value)(**(value.model_dump() | {"object_ref": obj, "evidence": ref}))
        if label == "shorten-again" or (newer and label == "text"):
            plugin, identity = Prefix(), PREFIX
            if not newer:
                plugin.maximum_chars = 12
                identity = StrategyVersion(name="workshop-long-prefix", version="1")
            (value,), omissions = Strategies(DefaultOrder(), plugin, (ORDER, identity)).apply(
                (value,)
            )
            assert not omissions
        return StoredSegment(
            ref,
            obj,
            value.locator,
            byte_address(value.text.encode()),
            value,
            value.compression,
            value.pinned,
        )

    older = tuple(segment(n, newer=False) for n in left)
    newer = tuple(segment(n, newer=True) for n in right)
    invalid = {i: "withdrawn" for i, n in enumerate(left) if labels[n] == "invalidation"}
    omitted = {
        (older[i].evidence, older[i].locator): "budget"
        for i, n in enumerate(left)
        if labels[n] == "removal"
    }
    result = classify(older, newer, invalid, omitted)
    assert [
        (
            c.kind,
            getattr(c, "replacement_kind", None),
            c.before,
            c.after,
            getattr(c, "before_pinned", None),
            getattr(c, "after_pinned", None),
        )
        for c in result
    ] == positions(labels, left, right, old_pins, new_pins)
    assert sorted(c.before for c in result if c.before is not None) == list(range(len(left)))
    assert sorted(c.after for c in result if c.after is not None) == list(range(len(right)))
    assert all(c.reason == "withdrawn" for c in result if c.kind == "invalidation")
    assert all(c.reason == "budget" for c in result if c.kind == "removal")
    for c in result:
        if c.kind == "replacement":
            a, b = older[c.before], newer[c.after]
            assert (c.evidence, c.locator, c.before_steps, c.after_steps) == (
                a.evidence,
                a.locator,
                a.item.compression,
                b.item.compression,
            )
            if c.replacement_kind == "text":
                assert not (a.item.pinned and b.item.pinned)
                for segment, key in ((a, left[c.before]), (b, right[c.after])):
                    if segment.item.pinned:
                        assert segment.item.text.encode("utf-8") == cited_text(
                            key, segment.evidence.revision
                        ).encode("utf-8")
                assert a.evidence == b.evidence and c.successor is None
            else:
                assert c.successor == b.evidence and a.evidence.revision != b.evidence.revision
    return result


@st.composite
def version_pairs(draw):
    labels = draw(st.lists(st.sampled_from(LABELS), max_size=18))
    left = draw(st.permutations([i for i, k in enumerate(labels) if k != "addition"]))
    right = draw(
        st.permutations([i for i, k in enumerate(labels) if k not in ("removal", "invalidation")])
    )
    old_pins = {i for i in left if draw(st.booleans())}
    new_pins = {i for i in right if draw(st.booleans())}
    return labels, left, right, old_pins, new_pins


@pytest.mark.case("five-way-partition-by-construction")
@settings(max_examples=100, deadline=None)
@given(pair=version_pairs())
@example(pair=(("shorten-again",) * 4, (0, 1, 2, 3), (2, 0, 3, 1), {0, 2}, {1, 2}))
def test_construction_labels_partition_both_versions(pair):
    compare(*pair)


@pytest.mark.case("named-version-diffs")
@pytest.mark.parametrize(
    ("labels", "left", "right"),
    [
        ((), (), ()),
        (("revision", "revision"), (0, 1), (0, 1)),
        (("invalidation", "retention"), (0, 1), (1,)),
        (("retention", "retention"), (0, 1), (1, 0)),
        (("removal", "addition"), (0,), (1,)),
        (("shorten-again",), (0,), (0,)),
    ],
    ids=[
        "empty",
        "full-replacement",
        "invalid-pin",
        "reordering",
        "drop-and-add",
        "same-revision-strategy-text",
    ],
)
def test_named_comparisons(labels, left, right):
    compare(labels, left, right)


@pytest.mark.case("knowledge-relabelled-segment")
def test_a_segment_under_another_knowledge_revision_is_a_replacement():
    """The same cited text gains, changes or loses its knowledge label; unchanged is retained."""
    plain = item("Recorded finding.", 1)
    labels = [
        None,
        *(Ref("knowledge", identifier("knw", 1), n, "synthetic-tenant") for n in (1, 2)),
    ]

    def stored(label):
        value = revise(plain, knowledge=asdict(label)) if label else plain
        address = byte_address(value.text.encode())
        source = Ref("information", identifier("obj", 1), 1, "synthetic-tenant")
        return StoredSegment(value.evidence, source, value.locator, address, value, (), True)

    for before in labels:
        for after in labels:
            (change,) = classify((stored(before),), (stored(after),), {}, {})
            assert (change.before, change.after) == (0, 0)
            if before == after:
                assert change.kind == "retention"
            else:
                assert (change.kind, change.replacement_kind) == ("replacement", "knowledge")


async def require_manual(w, case):
    requirements = case.context.requirements
    report = await requirements.evaluate(w.request(), case.gate)
    (optional,) = (a.requirement for a in report.assessments if not a.hard)
    async with transaction(w.database.store, w.ctx, False) as unit:
        profile = await (await unit.repository(RequirementProfile)).get(report.profile)
        manual = await (await unit.repository(Requirement)).get(optional)
    required = revise(manual, revision=manual.revision + 1, priority="required")
    members = [
        asdict(reference(required) if ref == optional else ref) for ref in profile.requirements
    ]
    await requirements.profiles.install(
        w.request(),
        revise(profile, revision=profile.revision + 1, requirements=members),
        (required,),
    )
    assert (await requirements.evaluate(w.request(), case.gate)).decision == "ready"
    return await case.context.project(
        w.request(), command(w, case.task, case.gate.stage, case.adapter)
    )


@pytest.mark.anyio
@pytest.mark.case("stored-text-replacement-and-present-access")
async def test_stored_strategy_pair_obeys_access(world, tmp_path, monkeypatch):
    w = world
    case = await build_s1(w, tmp_path, monkeypatch)
    ctx, adapter, task = case.context, case.adapter, case.task
    first = context_ref(case.package)
    discover = plugins.entry_points
    group_name = "eaief.context.compression"
    entry = EntryPoint(name=PREFIX.name, value=__name__ + ":prefix_factory", group=group_name)
    monkeypatch.setattr(
        plugins,
        "entry_points",
        lambda *, group: (
            (*discover(group=group), entry) if group == group_name else discover(group=group)
        ),
    )
    ctx.destinations[adapter] = replace(ctx.destinations[adapter], compression=PREFIX)
    second_package = await ctx.project(w.request(), command(w, task, case.gate.stage, adapter))
    second = context_ref(second_package)
    assert second_package.predecessor == first
    (a,) = (i for i in case.package.items if not i.pinned)
    (b,) = (i for i in second_package.items if not i.pinned)
    assert (a.evidence, a.locator) == (b.evidence, b.locator)
    assert (a.text, b.text) == (case.manual, case.manual[:4])
    before, after = case.package.items.index(a), second_package.items.index(b)
    expected = dict(
        kind="replacement",
        replacement_kind="text",
        before=before,
        after=after,
        evidence=asdict(a.evidence),
        successor=None,
        locator=a.locator,
        before_steps=(),
        after_steps=("workshop-prefix@1:prefix",),
        before_pinned=False,
        after_pinned=False,
    )
    entitled = await ctx.diff(w.request(), task, first, second)
    assert [c.kind for c in entitled.changes].count("retention") == 1
    assert [asdict(c) for c in entitled.changes if c.kind != "retention"] == [expected]
    async with transaction(w.database.store, w.ctx, False) as unit:
        raw = await read_changes(unit, first, second)
        assert raw == entitled.changes
        intact = await (await context_data(unit)).snapshot(second)
    third_package = await require_manual(w, case)
    third = context_ref(third_package)
    mixed = await ctx.diff(w.request(), task, second, third)
    (pair,) = (change for change in mixed.changes if change.kind == "replacement")
    assert (pair.replacement_kind, pair.before_pinned, pair.after_pinned) == ("text", False, True)
    assert (pair.before_steps, pair.after_steps) == (b.compression, ())
    assert third_package.items[pair.after].text.encode("utf-8") == case.manual.encode("utf-8")
    reverse = await ctx.diff(w.request(), task, third, second)
    (back,) = (change for change in reverse.changes if change.kind == "replacement")
    assert (back.replacement_kind, back.before_pinned, back.after_pinned) == ("text", True, False)
    await w.identity.assign_roles(w.request(), case.visitor, ())
    visitor = replace(w.ctx, principal=case.visitor.id)
    limited = await ctx.inspector.diff(w.request(visitor), task, first, second)
    assert len(limited.changes) == len(entitled.changes)
    assert [asdict(c) for c in limited.changes] == [
        asdict(entitled.changes[0]),
        {"state": "withheld"},
    ]
    assert limited.changes[0].kind == "retention"
    for old, new in ((limited.previous, entitled.current), (entitled.previous, limited.current)):
        assert disclose(old, new, raw).changes == limited.changes
    concealed = await ctx.inspector.diff(w.request(visitor), task, second, third)
    assert len(concealed.changes) == len(mixed.changes)
    assert [asdict(c) for c in concealed.changes] == [
        asdict(mixed.changes[0]),
        {"state": "withheld"},
    ]
    assert concealed.changes[0].kind == "retention"
    for view, pos in ((limited.previous, before), (limited.current, after)):
        assert view.items[pos].model_dump() == {"state": "withheld", "position": pos}
    assert (await ctx.diff(w.request(), task, first, second)).changes == entitled.changes

    case.path.unlink()
    await case.catalog.ingest(case.source)
    async with transaction(w.database.store, w.ctx, False) as unit:
        store = await context_data(unit)
        left, right = await store.snapshot(first), await store.snapshot(second)
        assert left.segments[before].item is right.segments[after].item is None
        assert classify(left.segments, intact.segments, {}, {}) == raw
        assert [
            asdict(c)
            for c in classify(left.segments, right.segments, {}, {})
            if c.kind != "retention"
        ] == [expected]
        assert all(c.kind == "retention" for c in classify(left.segments, left.segments, {}, {}))
        erased_pin = await store.snapshot(third)
        assert erased_pin.segments[pair.after].item is None
        assert classify(right.segments, erased_pin.segments, {}, {}) == mixed.changes
    assert (await ctx.diff(w.request(), task, first, second)).changes == entitled.changes
