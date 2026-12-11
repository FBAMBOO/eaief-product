"""Positive and negative controls for registered descriptors and untrusted plan graphs."""

from datetime import UTC, datetime

import pytest

from eaief.kernel.clock import ControllableClock
from eaief.kernel.errors import InvalidPlugin, InvalidValue
from eaief.kernel.plugins import Plugin, PluginManifest
from eaief.kernel.refs import Ref
from eaief.model import AdapterManifest, Capability, JsonObject, Plan, PlanStep, RegisterCapability
from eaief.services.capabilities import descriptions_match, validate_registration
from eaief.services.planning import required_capabilities
from tests.storage.examples import Examples, context

pytestmark = pytest.mark.unit


@pytest.fixture
def samples():
    return Examples(ControllableClock(datetime(2025, 1, 1, tzinfo=UTC)), context())


def descriptor(samples, **changes):
    fields = dict(
        name="Record an observation",
        input_schema=JsonObject({"type": "object"}),
        output_schema=JsonObject({"type": "string"}),
        effect="reversible_write",
        permissions=("record observation",),
        cost_unit="call",
        supports_idempotency=False,
    )
    return Capability(**samples.envelope("cap"), **(fields | changes))


def adapter(samples, **changes):
    fields = dict(
        name="workshop-observer",
        version="1.0",
        port="Tool",
        capabilities=(),
        control_modes=(),
        observable_fields=(),
        limitations=(),
    )
    return AdapterManifest(**(samples.envelope("adp") | fields | changes))


def installed(manifest):
    plugin = PluginManifest(
        name=manifest.name,
        version=manifest.version,
        port=manifest.port,
        capabilities=(),
        configuration_schema={},
    )

    def factory(_settings):
        pytest.fail("Descriptor validation invoked a tool factory.")

    return {manifest.name: Plugin(plugin, factory)}


def registration(samples, capability, manifest):
    return RegisterCapability(
        **samples.envelope("cmd"),
        idempotency_key="register-once",
        capability=capability,
        adapter=Ref("adapter", manifest.id, manifest.revision, manifest.tenant),
    )


@pytest.mark.ac("WP12-A1")
@pytest.mark.case("known-adapter-and-valid-schemas")
def test_registration_checks_exact_installed_revision_without_opening_tool(samples):
    manifest = adapter(samples)
    command = registration(samples, descriptor(samples), manifest)
    assert validate_registration(command, manifest, installed(manifest)) is None
    with pytest.raises(InvalidPlugin):
        validate_registration(command, manifest, {})
    with pytest.raises(InvalidPlugin):
        validate_registration(command, adapter(samples), installed(manifest))
    with pytest.raises(InvalidPlugin):
        validate_registration(command, manifest, installed(adapter(samples, version="2.0")))
    with pytest.raises(InvalidPlugin):
        validate_registration(command, manifest, installed(adapter(samples, port="PolicyEngine")))
    other = adapter(samples, tenant="other")
    with pytest.raises(InvalidValue):
        validate_registration(registration(samples, descriptor(samples), other), other, {})


@pytest.mark.ac("WP12-A1")
@pytest.mark.case("each-schema-and-effect")
@pytest.mark.parametrize("field", ["input_schema", "output_schema"])
def test_malformed_registered_schema_is_rejected_in_both_positions(samples, field):
    manifest = adapter(samples)
    malformed = descriptor(samples, **{field: JsonObject({"type": "sentence"})})
    with pytest.raises(InvalidValue):
        validate_registration(
            registration(samples, malformed, manifest), manifest, installed(manifest)
        )
    with pytest.raises(InvalidValue):
        descriptor(samples, effect="unclassified")


@pytest.mark.ac("WP12-A1")
@pytest.mark.case("description-drift")
@pytest.mark.parametrize(
    "changed",
    [
        {"effect": "read"},
        {"supports_idempotency": True},
        {"input_schema": JsonObject({"type": "integer"})},
        {"output_schema": JsonObject({"type": "object"})},
    ],
)
def test_registration_is_authoritative_when_a_descriptor_changes(samples, changed):
    original = descriptor(samples)
    assert descriptions_match(original, descriptor(samples))
    assert not descriptions_match(original, descriptor(samples, **changed))


def plan(samples, graph):
    capability = Ref("capability", samples.ids.new("cap"), 1, samples.ctx.tenant)
    task = Ref("task", samples.subject, 1, samples.ctx.tenant)
    return Plan(
        **samples.envelope("pln"),
        task=task,
        steps=tuple(
            PlanStep(key=k, capability=capability, dependencies=dep, criteria=(), control_points=())
            for k, dep in graph
        ),
    )


@pytest.mark.ac("WP12-A2")
@pytest.mark.case("forward-references-and-opaque-step-names")
def test_valid_plan_accepts_forward_dependencies_without_interpreting_its_text(samples):
    ordered = plan(samples, [("record", ("pkg.object()",)), ("pkg.object()", ())])
    assert required_capabilities(ordered) == (ordered.steps[0].capability,)


@pytest.mark.ac("WP12-A2")
@pytest.mark.case("invalid-plan-graph")
@pytest.mark.parametrize(
    ("graph", "reason"),
    [
        ([("one", ()), ("one", ())], "unique"),
        ([("one", ("absent",))], "missing"),
        ([("one", ("one",))], "cycle"),
        ([("one", ("two",)), ("two", ("one",))], "cycle"),
    ],
)
def test_plan_rejects_invalid_graphs(samples, graph, reason):
    with pytest.raises(InvalidValue, match=reason):
        required_capabilities(plan(samples, graph))


@pytest.mark.ac("WP12-A2")
@pytest.mark.case("plan-reference-tenants")
@pytest.mark.parametrize("target", ["task", "previous", "capability"])
def test_plan_refuses_cross_tenant_references(samples, target):
    from eaief.kernel.canonical import canonical_json

    original = plan(samples, [("observe", ())])
    fields = original.model_dump(mode="json", exclude={"digest"})
    if target == "capability":
        fields["steps"][0]["capability"]["tenant"] = "other"
    elif target == "previous":
        fields[target] = dict(kind="plan", id=original.id, revision=1, tenant="other")
    else:
        fields[target]["tenant"] = "other"
    with pytest.raises(InvalidValue, match="tenant"):
        required_capabilities(Plan.model_validate_json(canonical_json(fields)))
