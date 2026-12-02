from datetime import UTC, datetime

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.kernel.clock import ControllableClock
from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PolicyRequest
from eaief.model.policy import Lattice
from eaief.services.policy import classify_risk, default_bundle, load_bundle
from eaief.services.policy.bundles import MAX_BYTES, MAX_DEPTH, MAX_NODES
from eaief.services.policy.risk import EFFECT, RISK, SCOPE
from tests.policy.examples import permit
from tests.storage.examples import Examples, context

pytestmark = [pytest.mark.unit, pytest.mark.ac("WP04-A6"), pytest.mark.case("policy-language")]

VALID = "rules: []\nlattice: {default: ordinary, levels: {ordinary: []}}\ndestinations: {}"
ORDER = {"public": [], "internal": ["public"], "private": ["internal"], "partner": ["public"]}


@pytest.mark.parametrize(
    "invalid",
    [
        VALID + "\nrules: []",
        VALID + "\nunknown: field",
        VALID + "\n---\n" + VALID,
        "x: " + "[" * (MAX_DEPTH + 1) + "]" * (MAX_DEPTH + 1),
        VALID + "\n#" + " " * MAX_BYTES,
        "x: &a [*a]",
        "x: [" + ",".join("a" for _ in range(MAX_NODES)) + "]",
        "x: &s " + "a" * 8192 + "\ny: [" + ",".join("*s" for _ in range(9)) + "]",
        "rules: !!binary YQ==",
        "rules: [",
        "[]",
        "",
        VALID.replace("ordinary: []", "ordinary: [ordinary]"),
        VALID.replace("ordinary: []", "ordinary: [missing]"),
        VALID.replace("default: ordinary", "default: absent"),
        VALID.replace("rules: []", "rules: [{id: a, effect: permit, action: read, extra: x}]"),
        VALID.replace(
            "rules: []", "rules: [{id: a, effect: forbid, action: read, obligations: [redact]}]"
        ),
        VALID.replace("rules: []", "rules: [{id: a, effect: permit, action: read, kind: absent}]"),
        VALID.replace(
            "rules: []",
            "rules: [{id: a, effect: permit, action: read, when: [{attribute: __class__, op: equals, value: x}]}]",
        ),
        VALID.replace(
            "rules: []",
            "rules: [{id: a, effect: permit, action: read, when: [{attribute: principal.id, op: invoke, value: x}]}]",
        ),
        VALID.replace(
            "rules: []",
            "rules: [{id: a, effect: permit, action: read}, {id: a, effect: forbid, action: read}]",
        ),
    ],
    ids=[
        "duplicate",
        "field",
        "second-document",
        "depth",
        "bytes",
        "recursive-alias",
        "nodes",
        "expanded-bytes",
        "tag",
        "syntax",
        "root",
        "empty",
        "cycle",
        "unknown-edge",
        "unknown-default",
        "rule-field",
        "forbid-obligation",
        "kind",
        "attribute-path",
        "operator",
        "rule-id",
    ],
)
def test_reject_invalid_bundle_and_accept_safe_alias(invalid, request):
    case = request.node.callspec.id
    stages = {
        "duplicate": "unique strings",
        "bytes": "size limit",
        "depth": "Policy bundle exceeds the structural limits",
        "nodes": "Policy bundle exceeds the structural limits",
        "recursive-alias": "Expanded policy exceeds the structural limits",
        "expanded-bytes": "Expanded policy exceeds the size limit",
        "tag": "Only string scalars",
        "second-document": "Invalid policy YAML",
        "syntax": "Invalid policy YAML",
        "root": "must be a mapping",
        "empty": "must be a mapping",
    }
    with pytest.raises(InvalidValue, match=stages.get(case, "Invalid policy bundle")):
        load_bundle(invalid)
    assert load_bundle(
        VALID.replace("default: ordinary", "default: &label ordinary").replace(
            "ordinary: []", "*label : []"
        )
    ) == load_bundle(VALID)


@given(
    st.sampled_from(list(EFFECT)),
    st.sampled_from(list(SCOPE)),
    st.sampled_from(list(ORDER)),
    st.sampled_from(list(EFFECT)),
    st.sampled_from(list(SCOPE)),
    st.sampled_from(list(ORDER)),
)
def test_risk_is_monotone(effect, scope, level, raised_effect, raised_scope, raised_level):
    lattice = Lattice(default="public", levels=ORDER)
    before = RISK.index(classify_risk(lattice, effect, level, scope))
    if EFFECT[raised_effect] >= EFFECT[effect]:
        assert RISK.index(classify_risk(lattice, raised_effect, level, scope)) >= before
    if SCOPE[raised_scope] >= SCOPE[scope]:
        assert RISK.index(classify_risk(lattice, effect, level, raised_scope)) >= before
    if level in lattice.lower[raised_level]:
        assert RISK.index(classify_risk(lattice, effect, raised_level, scope)) >= before


@given(st.lists(st.integers(min_value=0, max_value=255), min_size=1, max_size=8))
def test_risk_preserves_order_on_generated_partial_orders(edges):
    # Every edge points to an earlier level. The generator includes disconnected levels,
    # diamonds and paths whose rank exceeds the largest risk class.
    names = [f"level{i}" for i in range(len(edges))]
    graph = {
        name: [lower for j, lower in enumerate(names[:i]) if edges[i] & (1 << j)]
        for i, name in enumerate(names)
    }
    lattice = Lattice(default=names[0], levels=graph)
    for upper in names:
        limit = RISK.index(classify_risk(lattice, "read", upper, "single"))
        for lower in lattice.lower[upper]:
            assert RISK.index(classify_risk(lattice, "read", lower, "single")) <= limit


@example("unknown", "public", "single")
@example("read", "unknown", "single")
@example("read", "public", "unknown")
@given(st.text(), st.text(), st.text())
def test_risk_is_total_and_unknown_is_critical(effect, level, scope):
    lattice = Lattice(default="public", levels=ORDER)
    result = classify_risk(lattice, effect, level, scope)
    assert result in RISK
    if effect not in EFFECT or scope not in SCOPE or level not in ORDER:
        assert result == "critical"
    assert classify_risk(lattice, "read", "public", "single") == "low"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case", ["above", "unknown-level", "unknown-destination", "incomparable", "wrong-kind"]
)
async def test_egress_uses_referenced_destination_and_partial_order(case):
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    ctx = context()
    ids = Examples(clock, ctx).ids
    dest = Ref("other_registered", ids.new("dst"), 1, ctx.tenant)
    source = JsonObject(
        {
            "rules": [permit("egress.*")],
            "lattice": {"default": "public", "levels": ORDER},
            "destinations": {dest.id: "internal"},
        }
    )
    engine = BuiltinEngine(clock)
    await engine.load(ctx, source)

    async def decide(resource, attrs):
        return (
            await engine.decide(
                ctx,
                PolicyRequest(
                    action="egress.model", resource=resource, attributes=JsonObject(attrs)
                ),
            )
        ).effect

    bad = (
        Ref("other_registered", ids.new("dst"), 1, ctx.tenant)
        if case == "unknown-destination"
        else (Ref("artifact", dest.id, 1, ctx.tenant) if case == "wrong-kind" else dest)
    )
    level = {"above": "private", "unknown-level": "unregistered", "incomparable": "partner"}.get(
        case, "public"
    )
    assert await decide(bad, {"classification": level, "ceiling": "private"}) == "deny"
    assert await decide(dest, {"classification": "internal"}) == await decide(dest, {}) == "permit"


@pytest.mark.anyio
@pytest.mark.parametrize("effect", ["permit", "forbid"])
async def test_missing_operand_after_false_term_names_attribute(effect):
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    ctx = context()
    ref = Ref("task", Examples(clock, ctx).subject, 1, ctx.tenant)
    cond = [
        {"attribute": "resource.attributes.first", "op": "equals", "value": "match"},
        {"attribute": "resource.attributes.status", "op": "equals", "value": "closed"},
    ]
    source = default_bundle().unpack() | {
        "rules": [permit("read"), permit("read", id="condition", effect=effect, when=cond)]
    }
    engine = BuiltinEngine(clock)
    await engine.load(ctx, JsonObject(source))

    async def decide(attrs):
        return await engine.decide(
            ctx, PolicyRequest(action="read", resource=ref, attributes=JsonObject(attrs))
        )

    refused = await decide({"first": "different"})
    assert refused.effect == "deny" and "resource.attributes.status" in str(
        await engine.explain(ctx, refused)
    )
    assert (await decide({"first": "different", "status": "open"})).effect == "permit"


def test_bundle_requires_known_destination_ceiling_and_registered_destination_ids():
    from eaief.kernel.ids import IdGenerator
    from eaief.model.policy import Bundle

    ids = IdGenerator(ControllableClock(datetime(2025, 1, 1, tzinfo=UTC)))
    data = default_bundle().unpack()
    good = ids.new("dst")
    for key, ceiling in ((good, "unregistered"), (ids.new("obj"), "internal")):
        with pytest.raises(InvalidValue):
            Bundle.read(JsonObject(data | {"destinations": {key: ceiling}}))
    assert (
        Bundle.read(JsonObject(data | {"destinations": {good: "internal"}})).destinations[good]
        == "internal"
    )
