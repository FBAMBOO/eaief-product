"""A citation in a stored model input must satisfy the task's evidence rule independently."""

import json
from copy import deepcopy
from dataclasses import asdict, replace

import pytest

from eaief.kernel.canonical import canonical_json
from eaief.model import (
    AuthorityScope,
    ContextPackage,
    GatePublication,
    RecordFormat,
    StrategyVersion,
    SufficiencyReport,
)
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.services.requirements.publication import publish_gate
from eaief.services.requirements.store import reference
from eaief.services.verification import Formats, FormatVersion, InstalledVerifier, Verification
from tests.acceptance.test_context_projection import command, service
from tests.catalog.examples import finding, witnesses
from tests.contract.test_model_observation_recovery import EXCHANGE, MODEL, provider
from tests.requirements.examples import gate, register, requirement, revise, source, spec, workshop
from tests.security.test_provider_transport import Keys, peer

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("stored-evidence-authority"),
]


async def record_verification(context, catalogue, w):
    fmt = RecordFormat(
        name="Workshop finding",
        version="1",
        type_id=catalogue.key.name,
        type_version=catalogue.key.version,
        type_revision=1,
        subjects="/record/subjects",
        predicate="/record/predicate",
        conclusion="/record/conclusion",
        status="/record/status",
        authority="/authority",
        validity="/validity",
        ordered=True,
    )
    address = await Formats(context.policy).register(w.request(), fmt)
    installed = InstalledVerifier.load(
        StrategyVersion(name="structured-record", version="1"),
        frozenset({"record", "abstention"}),
        needs_format=True,
        timeout=2,
    )
    return Verification(context, (FormatVersion(fmt.name, fmt.version, address),), (installed,))


async def observe(w, context, adapter, package, text):
    async with peer() as (url, received, replies, _):
        model = provider(w, context.destinations[adapter].resource, url, Keys())
        model.context_inputs = context
        reply = deepcopy(EXCHANGE["response"])
        reply["choices"][0]["message"]["content"] = text
        replies.append((200, canonical_json(reply)))
        call = await model.complete_context(
            w.request(), package.task, package.stage, adapter, context_ref(package)
        )
        assert len(received) == 1
        observed = await model.readback(w.request(), call.observation.id)
        assert observed.output == text
        return call.observation


@pytest.mark.parametrize(
    ("record_roles", "source_roles", "source_domain", "failed_check", "code"),
    [
        (
            ("North", "West"),
            ("North", "West"),
            "Workshop",
            "identity",
            "subjects_or_predicate_mismatch",
        ),
        (
            ("North", "South"),
            ("North", "South"),
            "Calibration office",
            "authority",
            "outside_authority",
        ),
        (("North", "South"), ("North",), "Workshop", "authority", "outside_authority"),
    ],
    ids=["one-shared-identifier", "wrong-authority-domain", "source-outside-its-scope"],
)
async def test_cited_record_must_match_identity_and_authority(
    world, record_roles, source_roles, source_domain, failed_check, code
):
    w = world
    catalogue, gates = await workshop(w)
    context, adapter = await service(w, gates)
    context.destinations[adapter] = replace(context.destinations[adapter], model=MODEL)
    s = spec(w)
    task = w.target("task", "tsk")
    member = requirement(w)
    scope = AuthorityScope(
        domain="Workshop", subjects=("North", "South", "West"), predicates=("inspection",)
    )
    member = revise(
        member,
        evidence_rule=member.evidence_rule.model_dump(mode="json")
        | {"authority": scope.model_dump(mode="json")},
    )
    await register(w, gates, task, s, (member,))
    await source(catalogue, {"Applicable": finding(s.subjects)}, s.subjects)
    second = await catalogue.source(
        {"Additional": finding(record_roles)}, source_roles, "inspection", domain=source_domain
    )
    await catalogue.ingest(second)
    await catalogue.derive(second)
    now = catalogue.later()
    g = gate(w, task)
    report = await gates.evaluate(w.request(), g)
    refs = {row.locator: ref for row, ref in await witnesses(w)}
    good, other = refs["Applicable.json"], refs["Additional.json"]
    assert report.evidence == (good,)

    # Model an existing report that also disclosed a contextual record. The
    # finality, capture, subject roles and source scope still come from storage.
    old = revise(report, id=w.service.ids.new("suf"), evidence=[asdict(good), asdict(other)])
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.repository(SufficiencyReport)).append(old, 0)
        await publish_gate(
            unit,
            task,
            g.stage,
            GatePublication(
                report=reference(old),
                specification=reference(s),
                as_of=now,
                known_at=now,
                condition_details=(),
            ),
        )
    package = await context.project(w.request(), command(w, task, g.stage, adapter))
    assert isinstance(package, ContextPackage)
    assert {item.evidence for item in package.items} == {good, other}
    parts = [
        {
            "claim": {
                "kind": "record",
                "subjects": list(s.subjects),
                "predicate": "inspection",
                "value": "sealed",
                "citations": [{"evidence": asdict(ref), "pointer": "/conclusion"}],
            }
        }
        for ref in (good, other)
    ]
    text = json.dumps({"format": "eaief.claim-answer", "version": 1, "parts": parts})
    observation = await observe(w, context, adapter, package, text)
    verification = await record_verification(context, catalogue, w)
    assessed = (await verification.assess(w.request(), task, observation)).assessed
    (positive_claim, positive), (negative_claim, negative) = assessed
    assert positive_claim.citations == (good,) and negative_claim.citations == (other,)
    assert positive.outcome == "supported" and positive.witnesses == (good,)
    assert positive.identity_matches and positive.authoritative and positive.final_in_force
    assert negative.outcome == "unsupported" and not negative.witnesses
    assert negative.identity_matches == (failed_check == "authority")
    assert not negative.authoritative
    assert (failed_check, code) in {(r.check, r.code) for r in negative.check_reasons}
