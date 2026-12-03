import json
from importlib.resources import files
from pathlib import Path

import jsonschema
import pytest

from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PolicyRequest
from eaief.model.policy import Bundle
from eaief.ports.testing import policy_engine_kit
from tests.policy.examples import permit
from tests.policy.portable import document, literal_property, portable
from tests.storage.examples import context

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP04-A3"),
    pytest.mark.case("portable-operands"),
]


@pytest.fixture
def example_request():
    clock = SystemClock()
    ctx = context()
    return clock, ctx, Ref("task", IdGenerator(clock).new("tsk"), 1, ctx.tenant)


@pytest.mark.anyio
async def test_generated_literals_match_builtin_and_opa_stub(example_request):
    await literal_property(*example_request)


@pytest.mark.anyio
async def test_opa_stub_runs_shared_decision_table(example_request):
    clock, ctx, ref = example_request
    await policy_engine_kit.check_behaviour(portable(clock)[1], ctx, ref)


@pytest.mark.anyio
@pytest.mark.parametrize("op", ["equals", "contains"])
@pytest.mark.parametrize("effect", ["permit", "forbid"])
async def test_attribute_operands_missing_types_and_positive_control(example_request, op, effect):
    clock, ctx, ref = example_request
    term = {
        "attribute": "resource.attributes.left",
        "op": op,
        "value_attribute": "resource.attributes.right",
    }
    rule = permit("read", id="pair", effect=effect, when=[term])
    data = document(*([permit("read")] if effect == "forbid" else []), rule)
    valid = "curator" if op == "equals" else ["curator"]
    for engine in portable(clock):
        await engine.load(ctx, data)
        for attrs, expected in [
            ({"left": valid, "right": "curator"}, "permit" if effect == "permit" else "deny"),
            ({"left": valid, "right": "other"}, "deny" if effect == "permit" else "permit"),
            ({"left": valid}, "deny"),
            ({"right": "curator"}, "deny"),
            ({"left": valid, "right": ["curator"]}, "deny"),
            ({"left": 5, "right": "curator"}, "deny"),
        ]:
            d = await engine.decide(
                ctx, PolicyRequest(action="read", resource=ref, attributes=JsonObject(attrs))
            )
            assert d.effect == expected
            if "left" not in attrs or "right" not in attrs:
                missing = "left" if "left" not in attrs else "right"
                assert any(
                    "resource.attributes." + missing in reason
                    for reason in await engine.explain(ctx, d)
                )


def test_published_bundle_schema_describes_exclusive_operands():
    schema = json.loads(
        files("eaief.services.policy").joinpath("bundle.schema.json").read_text(encoding="utf-8")
    )
    assert schema == Bundle.model_json_schema()
    validator = jsonschema.Draft202012Validator(schema)
    for right, valid in [
        ({"value": "curator"}, True),
        ({"value_attribute": "principal.id"}, True),
        ({}, False),
        ({"value": "curator", "value_attribute": "principal.id"}, False),
        ({"value_attribute": "arbitrary.secret"}, False),
    ]:
        data = document(
            permit("read", when=[{"attribute": "resource.id", "op": "equals", **right}])
        )
        assert validator.is_valid(data.unpack()) is valid
        if valid:
            Bundle.read(data)
        else:
            with pytest.raises(InvalidValue):
                Bundle.read(data)


def test_alternative_engines_guide_explains_authoring_and_evaluation_boundary():
    page = (Path(__file__).resolve().parents[2] / "docs/user/policy.md").read_text(encoding="utf-8")
    intro = page.split("## Alternative engines", 1)[1].strip().split("\n\n", 1)[0].lower()
    for concept in (
        "conditions only",
        "selection",
        "combination",
        "obligations",
        "lattice",
        "portable",
        "issues/12",
    ):
        assert concept in intro


@pytest.mark.anyio
async def test_administration_requires_exact_selector_or_admin_namespace(example_request):
    clock, ctx, ref = example_request
    from eaief.ports.testing.policy import check_action_selectors

    for engine in portable(clock):
        await check_action_selectors(engine, ctx, ref)


def test_identity_guide_explains_last_key_loss_next_to_acknowledgement():
    guide = (Path(__file__).resolve().parents[2] / "docs/user/identity.md").read_text(
        encoding="utf-8"
    )
    nearby = (
        guide.split("acknowledge_lockout=True", 1)[1].split("The `Authenticator`", 1)[0].lower()
    )
    for term in (
        "authority",
        "credentials",
        "last key",
        "revok",
        "rotat",
        "expir",
        "offline recovery",
    ):
        assert term in nearby


def test_policy_guide_explains_shared_engine_budget_and_timeout_result():
    guide = (Path(__file__).resolve().parents[2] / "docs/user/policy.md").read_text(
        encoding="utf-8"
    )
    paragraph = next(p.lower() for p in guide.split("\n\n") if "one third" in p)
    for term in ("remaining", "load", "decide", "explain", "audit", "403", "policy-denied"):
        assert term in paragraph
