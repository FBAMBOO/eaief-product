"""Pins, strategy declarations, whole-item budgets and destination ceilings."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from eaief.kernel.errors import InvalidValue, MissingRecord
from eaief.model import ContextBlock, ContextItem, ContextPackage, JsonObject, TokenUsage
from eaief.model.context import ContextBudget, StrategyVersion
from eaief.model.context_address import context_ref, lineage
from eaief.model.policy import Lattice
from eaief.model.state_machines import SourceState
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.services.context.knowledge import Contribution, merge
from eaief.services.context.planning import ceiling_filter, fit
from eaief.services.context.render import render, render_package
from eaief.services.context.strategies import (
    COMPRESSION,
    ORDER,
    DefaultOrder,
    Strategies,
    WholeSegments,
)
from tests.acceptance.test_context_projection import command, service
from tests.acceptance.test_context_rendering import item, reference, selection
from tests.catalog.examples import finding
from tests.oracles.context_frames import ceiling_result, minimum_bytes, parse
from tests.policy.examples import permit
from tests.requirements.examples import gate, register, requirement, revise, source, spec, workshop

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08")]
LEVELS = ("public", "internal", "confidential", "restricted")
LATTICE = Lattice(
    default="public",
    levels={level: list(LEVELS[i - 1 : i]) if i else [] for i, level in enumerate(LEVELS)},
)
BUILTINS = Strategies(DefaultOrder(), WholeSegments(), (ORDER, COMPRESSION))


async def counter(ctx, request):
    return TokenUsage(basis="actual", count=len(request.messages[0].content.encode()))


class Prefix:
    lossless = False
    derivation = "prefix"
    maximum_chars = 4

    def apply(self, text):
        return text[: self.maximum_chars]


@pytest.mark.anyio
@pytest.mark.case("pin-fit-or-labelled-shortfall")
@settings(max_examples=70, deadline=None)
@given(
    st.lists(st.tuples(st.booleans(), st.integers(1, 40)), min_size=1, max_size=8),
    st.integers(-500, 1600),
)
async def test_generated_pins_and_framed_budget(rows, margin):
    values = tuple(
        item("Original record " + "z" * length, n + 1, pin=pin)
        for n, (pin, length) in enumerate(rows)
    )
    seed = selection(values)
    mandatory = minimum_bytes(render(seed, values), values)
    maximum = max(0, mandatory + margin)
    result = await fit(
        None,
        seed,
        ContextBudget(maximum=maximum),
        LATTICE,
        "workshop-reader",
        counter,
        None,
        BUILTINS,
    )
    if isinstance(result, ContextBlock):
        assert result.reason == "budget" and maximum < mandatory
        assert result.shortfall == TokenUsage(basis="actual", count=mandatory - maximum)
    else:
        fitted, usage = result
        assert usage.count == len(render(fitted, fitted.items).encode()) <= maximum
        assert usage.basis == "actual"
        assert {(i.evidence, i.text) for i in fitted.items if i.pinned} == {
            (i.evidence, i.text) for i in values if i.pinned
        }
        assert [i.pinned for i in fitted.items] == sorted(
            [i.pinned for i in fitted.items], reverse=True
        )
        assert {o.evidence for o in fitted.omissions} == {i.evidence for i in values} - {
            i.evidence for i in fitted.items
        }


@pytest.mark.case("generated-egress-ceilings")
@given(
    st.lists(st.tuples(st.sampled_from(LEVELS), st.booleans()), min_size=1, max_size=12),
    st.sampled_from(LEVELS),
)
def test_generated_destination_ceiling_and_pinned_refusal(rows, ceiling):
    values = tuple(
        item("A registered finding", n + 1, pin=pin, level=level)
        for n, (level, pin) in enumerate(rows)
    )
    expected = ceiling_result(values, LEVELS, ceiling)
    result = ceiling_filter(values, LATTICE.lower[ceiling])
    if expected is None:
        assert (
            isinstance(result, ContextItem)
            and result.pinned
            and result.classification not in LATTICE.lower[ceiling]
        )
    else:
        kept, omissions = result
        assert {i.evidence for i in kept} == expected
        assert all(o.reason == "classification" for o in omissions)
        assert {o.evidence for o in omissions} == {i.evidence for i in values} - expected


@pytest.mark.case("knowledge-contribution-ceiling")
@given(
    st.lists(st.sampled_from(LEVELS), min_size=1, max_size=5),
    st.sampled_from(LEVELS),
    st.sets(st.integers(1, 5)),
)
def test_generated_knowledge_contributions_respect_the_ceiling_and_the_gate(rows, ceiling, chosen):
    """An item with one support above the ceiling brings neither text nor label. Otherwise each
    support enters once: the gate's own segments keep their place, text and pin."""
    supports = tuple(item(f"Support {n}", n, False, level) for n, level in enumerate(rows, 1))
    gate_items = tuple(
        i.model_copy(update={"pinned": True})
        for i in supports
        if int(i.locator.rsplit("/", 1)[1]) in chosen
    )
    gate_items = (item("Another finding", 9), *gate_items)
    first, second = reference("knowledge", "knw"), reference("knowledge", "knw", 2)
    claim = SimpleNamespace(subjects=("North", "South"), predicate="inspection")
    seed = selection(gate_items)
    allowed = LATTICE.lower[ceiling]
    offered = Contribution(first, claim, supports, frozenset())
    again = Contribution(second, claim, supports[:1], frozenset())
    merged = merge(seed, (offered, again), allowed)
    levels = {level for level in rows if LEVELS.index(level) > LEVELS.index(ceiling)}
    present = {i.evidence for i in gate_items}
    if levels:
        winner = {i.evidence: second for i in supports[:1] if i.classification in allowed}
    else:
        winner = {i.evidence: first for i in supports}
    assert [i.evidence for i in merged.items[: len(gate_items)]] == [i.evidence for i in gate_items]
    assert {i.evidence: i.knowledge for i in merged.items if i.knowledge} == winner
    assert {i.evidence for i in merged.items} == present | set(winner)
    for n, value in enumerate(merged.items):
        if n < len(gate_items):
            assert (value.text, value.pinned, value.subjects) == (gate_items[n].text, True, ())
        else:
            assert not value.pinned and value.subjects == claim.subjects
            assert value.predicate == claim.predicate
    assert {o.evidence for o in merged.omissions} == (
        {i.evidence for i in supports} - {i.evidence for i in merged.items} if levels else set()
    )
    assert all(o.reason == "classification" for o in merged.omissions)


@pytest.mark.anyio
@pytest.mark.case("lossy-prefix-pins-and-declared-bounds")
async def test_strategy_never_receives_a_pin_and_fails_closed():
    seen = []

    class Checked(Prefix):
        def apply(self, text):
            seen.append(text)
            return super().apply(text)

    values = (item("Mandatory record"), item("Optional record", 2, pin=False))
    seed = selection(values)
    ident = StrategyVersion(name="workshop-prefix", version="1")

    async def check(plugin):
        return await fit(
            None,
            seed,
            ContextBudget(maximum=None),
            LATTICE,
            "model",
            counter,
            None,
            Strategies(DefaultOrder(), plugin, (ORDER, ident)),
        )

    fitted, _ = await check(Checked())
    assert seen == ["Optional record"] and [i.text for i in fitted.items] == [
        "Mandatory record",
        "Opti",
    ]
    assert not fitted.items[0].compression and fitted.items[1].compression == (
        "workshop-prefix@1:prefix",
    )

    class Fault(Prefix):
        def __init__(self, mode):
            self.mode = mode

        def apply(self, text):
            if self.mode == "exception":
                raise RuntimeError()
            return "xxxx" if self.mode == "not derived" else text

    for faulty in ("not derived", "too long", "exception"):
        assert (await check(Fault(faulty))).reason == "strategy"
    complete, _ = await check(WholeSegments())
    assert [i.text for i in complete.items] == [i.text for i in values]
    both, duplicates = BUILTINS.apply((values[1], values[1], values[0]))
    assert both == values and [(o.reason, o.evidence) for o in duplicates] == [
        ("duplicate", values[1].evidence)
    ]


@pytest.mark.anyio
@pytest.mark.case("stored-budget-unknown-and-estimator")
async def test_budget_refusals_and_positive_on_both_stores(world):
    w = world
    catalog, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    destination = projection.destinations[adapter]
    task = w.target("task", "tsk")
    s = spec(w, constraints=("Keep the required finding.",))
    await register(
        w, gates, task, s, (requirement(w), requirement(w, predicate="colour", priority="optional"))
    )
    await source(catalog, {"required": finding(s.subjects, "Required finding")}, s.subjects)
    optional_source = await source(
        catalog,
        {"optional": finding(s.subjects, "Optional finding") | {"predicate": "colour"}},
        s.subjects,
        "colour",
    )
    catalog.later()
    g = gate(w, task)
    report = await gates.evaluate(w.request(), g)
    assert report.decision == "ready"

    async def build(**changes):
        return await projection.project(
            w.request(), revise(command(w, task, g.stage, adapter), **changes)
        )

    permitted = await build()
    assert (
        isinstance(permitted, ContextPackage)
        and permitted.pins_required == permitted.pins_retained == 2
    )
    assert permitted.tokens.count == len(render_package(permitted).encode())
    # The draft checkpoint-one envelope used a different encoding under the provisional name.
    with pytest.raises(InvalidValue):
        render_package(revise(permitted, pins_required=None, pins_retained=None))
    assert permitted.cached_tokens.basis == permitted.relevant_tokens.basis == "unknown"
    needed = minimum_bytes(render_package(permitted), permitted.items)
    narrow = await build(budget={"maximum": needed})
    assert [i.text for i in narrow.items] == ["Required finding"]
    assert [(o.evidence, o.reason) for o in narrow.omissions] == [
        (permitted.items[-1].evidence, "budget")
    ]
    assert [r.text for r in parse(render_package(narrow)) if r.kind == "omission"] == ["budget"]
    short = await build(budget={"maximum": needed - 1})
    assert (
        short.reason == "budget"
        and short.shortfall.count == 1
        and short.shortfall.basis == "estimated"
    )
    projection.destinations[adapter] = replace(destination, budget=None)
    cmd = command(w, task, g.stage, adapter)
    ctx = w.request()
    blocked = await projection.project(ctx, cmd)
    assert (
        blocked == ContextBlock(reason="budget", decision="ready")
        and await projection.project(ctx, cmd) == blocked
    )

    async def unknown(*args):
        return TokenUsage(basis="unknown", count=None)

    projection.destinations[adapter] = replace(destination, local_count_tokens=unknown)
    assert await build() == ContextBlock(reason="unknown_count", decision="ready")
    projection.destinations[adapter] = replace(
        destination, local_count_tokens=unknown, estimator=destination.local_count_tokens
    )
    estimated = await build()
    assert (
        estimated.tokens.basis == "estimated" and estimated.tokens.estimator == "test byte counter"
    )

    async def redeem():
        return await projection.prepare_context(
            w.request(),
            task,
            g.stage,
            adapter,
            context_ref(narrow),
            destination.resource,
            destination.model,
        )

    assert narrow.omissions[0].evidence.id in (await redeem()).text
    await catalog.sources.transition(w.request(), optional_source, SourceState.REVOKED)
    with pytest.raises(MissingRecord, match=r"^Source unavailable\.$"):
        await redeem()


@pytest.mark.anyio
@pytest.mark.case("unknown-whole-input-known-items")
async def test_unknown_total_with_known_items_requires_an_estimator(world):
    w = world
    catalog, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    destination = projection.destinations[adapter]
    task = w.target("task", "tsk")
    s = spec(w)
    await register(w, gates, task, s, (requirement(w),))
    await source(catalog, {"signed": finding(s.subjects, "One substantiated finding.")}, s.subjects)
    catalog.later()
    g = gate(w, task)
    assert (await gates.evaluate(w.request(), g)).decision == "ready"
    observed = []

    async def count(ctx, req):
        text = req.messages[0].content
        item = text.startswith("⟦item ")
        observed.append(item)
        return (
            TokenUsage(basis="actual", count=len(text))
            if item
            else TokenUsage(basis="unknown", count=None)
        )

    async def build():
        return await projection.project(w.request(), command(w, task, g.stage, adapter))

    projection.destinations[adapter] = replace(destination, local_count_tokens=count)
    assert await build() == ContextBlock(reason="unknown_count", decision="ready")
    assert observed == [True, False]
    address = lineage(task, g.stage, adapter)
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert await (await context_data(unit)).head(address) is None
    projection.destinations[adapter] = replace(
        destination, local_count_tokens=count, estimator=destination.local_count_tokens
    )
    package = await build()
    assert observed == [True, False, True, False]
    assert package.items[0].tokens.basis == "actual"
    assert package.tokens == TokenUsage(
        basis="estimated",
        count=len(render_package(package).encode()),
        estimator="test byte counter",
    )
    async with transaction(w.database.store, w.ctx, False) as unit:
        data = await context_data(unit)
        assert await data.head(address) == context_ref(package)
        assert await data.get(context_ref(package)) == package


@pytest.mark.anyio
@pytest.mark.case("destination-rejects-or-omits-by-pin")
@pytest.mark.parametrize("high_is_hard", [True, False])
async def test_destination_policy_admits_exact_classification(world, high_is_hard):
    w = world
    cat, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    dest = projection.destinations[adapter].resource
    s = spec(w)
    task = w.target("task", "tsk")
    await register(
        w,
        gates,
        task,
        s,
        (
            requirement(w),
            requirement(w, predicate="colour", priority="required" if high_is_hard else "optional"),
        ),
    )
    await source(cat, {"primary": finding(s.subjects, "Public finding")}, s.subjects)
    high = await cat.source(
        {"other": finding(s.subjects, "Restricted finding") | {"predicate": "colour"}},
        s.subjects,
        "colour",
        ceiling="restricted",
    )
    await cat.ingest(high)
    await cat.derive(high)
    cat.later()
    reader = w.target("other_registered", "pri")
    await w.identity.create_principal(
        w.request(), reader, "Cleared reader", attributes=JsonObject({"clearance": "restricted"})
    )
    cleared = replace(w, ctx=replace(w.ctx, principal=reader.id))
    g = gate(cleared, task)
    report = await gates.evaluate(cleared.request(), g)
    assert report.decision == "ready" and len(report.evidence) == 2

    async def build():
        return await projection.project(cleared.request(), command(cleared, task, g.stage, adapter))

    full = await build()
    assert full.classification == "restricted" and {i.text for i in full.items} == {
        "Public finding",
        "Restricted finding",
    }
    await w.install(permit("*"), destinations={dest.id: "public"})
    low = await build()
    if high_is_hard:
        assert low == ContextBlock(reason="classification", decision="ready")
    else:
        assert [i.text for i in low.items] == ["Public finding"] and low.classification == "public"
        assert [o.reason for o in low.omissions] == ["classification"]
        assert "Restricted finding" not in render_package(low)
