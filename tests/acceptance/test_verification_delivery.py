"""Exercise real stored model answers, all dispositions, protected reads and shared lineage."""

import json
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from eaief.kernel.errors import MissingRecord, StorageConflict
from eaief.model import (
    AnswerSpan,
    BlankOutputDelivery,
    Claim,
    ClaimAssessment,
    ContextPackage,
    Delivery,
    ReasoningCertificate,
    ReleaseResult,
    StrategyVersion,
    Validation,
    VerificationProcedure,
)
from eaief.model.context_address import context_ref
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.model.verification import CitedValue, Proposition
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.services.requirements.store import reference
from eaief.services.verification import DeliveryGate, InstalledVerifier, ProfilePolicy
from tests.acceptance.test_context_projection import command, service
from tests.acceptance.test_verification_witnesses import observe, record_verification
from tests.catalog.examples import finding
from tests.contract.test_model_observation_recovery import MODEL
from tests.oracles.verification_delivery import check_certificate, verify_delivery
from tests.policy.examples import permit
from tests.requirements.examples import (
    gate,
    meta,
    register,
    requirement,
    revise,
    source,
    spec,
    workshop,
)

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("stored-delivery"),
]


async def scene(
    w,
    *,
    value="X",
    predicates=("inspection",),
    optional=(),
    without_evidence=(),
    left="North",
    configure_type=None,
):
    catalogue, gates = await workshop(w)
    if configure_type is not None:
        await configure_type(w, catalogue)
    context, adapter = await service(w, gates)
    context.destinations[adapter] = replace(context.destinations[adapter], model=MODEL)
    task = w.target("task", "tsk")
    s = spec(w, left=left)
    members = tuple(
        requirement(
            w,
            predicate=p,
            left=left,
            kind=catalogue.key.name,
            priority="optional" if p in optional else "required",
        )
        for p in predicates
    )
    profile = await register(w, gates, task, s, members)
    sources = {}
    for p in predicates:
        if p in without_evidence:
            continue
        sources[p] = await source(
            catalogue, {p: finding(s.subjects, value) | {"predicate": p}}, s.subjects, p
        )
    catalogue.later()
    g = gate(w, task)
    await gates.evaluate(w.request(), g)
    package = await context.project(w.request(), command(w, task, g.stage, adapter))
    assert isinstance(package, ContextPackage)
    verification = await record_verification(context, catalogue, w)
    verification.policies[reference(profile), s.task_type] = ProfilePolicy(
        StrategyVersion(name="Test profile", version="1"), "routine"
    )
    gate_service = DeliveryGate(verification)
    return SimpleNamespace(
        w=w,
        task=task,
        s=s,
        profile=profile,
        package=package,
        ctx=context,
        adapter=adapter,
        verify=verification,
        gate=gate_service,
        sources=sources,
        catalogue=catalogue,
    )


def part(t, *, value="X", kind="record", predicate="inspection", pointer="/conclusion", **extra):
    item = next(x for x in t.package.items if x.predicate == predicate)
    return {
        "claim": {
            "kind": kind,
            "subjects": list(t.s.subjects),
            "predicate": predicate,
            "value": value,
            "citations": [{"evidence": asdict(item.evidence), "pointer": pointer}],
            **extra,
        }
    }


def raw(*parts):
    return json.dumps(
        {"version": 1, "parts": list(parts), "format": "eaief.claim-answer"},
        ensure_ascii=False,
        indent=2,
    )


def release(t, obs):
    return ReleaseResult(
        **meta(t.w, "cmd"),
        idempotency_key=t.w.service.ids.new("req"),
        task=t.task,
        result=obs,
        validations=(),
    )


async def publish(t, cmd, *, request=None, replay=True):
    w = t.w
    request = request or w.request()
    ref = await t.gate.release(request, cmd)
    async with transaction(w.database.store, w.ctx, False) as unit:
        data = await delivery_data(unit)
        row = await data.get(ref)
        indexed = await data.claims(ref)
        measured = [
            (
                await (await unit.repository(Claim)).get(f.claim),
                await (await unit.repository(ClaimAssessment)).get(f.assessment),
            )
            for f in indexed
        ]
        validations = await unit.repository(Validation)
        val = await validations.get(row.validation)
        assert val.target == cmd.result and val.disposition == row.disposition
        certs = []
        for ref_c in val.certificates:
            cert = await (await unit.repository(ReasoningCertificate)).get(ref_c)
            proc = await (await unit.repository(VerificationProcedure)).get(cert.procedure)
            typ = ClaimAssessment if cert.result.id.startswith("asm_") else Validation
            expected = await (await unit.repository(typ)).get(cert.result)
            if replay:
                check_certificate(cert, expected, proc)
            certs.append((cert, expected, proc))
        assert len(certs) == 1 + len(indexed) + sum(
            sum(v.applies for v in a.verifiers) for _, a in measured
        )
    verify_delivery(row, measured)
    return ref, row, measured, certs


class LiteralConclusion:
    """Test extractor for a plain scalar that occupies the entire original answer."""

    def __init__(self, w):
        self.w = w

    async def extract(self, ctx, answer, package):
        if len(package.items) != 1 or answer != package.items[0].text:
            return ()
        item = package.items[0]
        return (
            Claim(
                **meta(self.w, "clm"),
                span=AnswerSpan(start=0, end=len(answer.encode())),
                subjects=item.subjects,
                predicate=item.predicate,
                conclusion=json.dumps(answer),
                material=True,
                citations=(item.evidence,),
                source_spans=(CitedValue(evidence=item.evidence, pointer="/conclusion"),),
                proposition=Proposition(kind="record", value=answer),
                epistemic_status=EpistemicStatus.ASSERTED,
                lifecycle_status=LifecycleStatus.RAW,
            ),
        )

    async def assess(self, *args):
        raise AssertionError("Extraction-only plugin selected to assess a claim")


async def test_stored_decisions_preserve_raw_and_have_one_lineage(world):
    w = world
    t = await scene(w)
    t.verify.verifiers += (
        InstalledVerifier(
            StrategyVersion(name="literal-scalar", version="1"),
            LiteralConclusion(w),
            frozenset(),
            False,
            1,
        ),
    )
    answers = ("", "X", "   ", raw(part(t)))
    observations = [await observe(w, t.ctx, t.adapter, t.package, a) for a in answers]
    previous = None
    addresses = []
    for n, observation in enumerate(observations):
        cmd = release(t, observation)
        request = w.request()
        ref, row, rows, _ = await publish(t, cmd, request=request)
        assert row.raw_answer == answers[n] and row.previous == previous
        assert ref.revision == n + 1 and (previous is None or ref.id == previous.id)
        assert await t.gate.release(request, cmd) == await t.gate.release(w.request(), cmd) == ref
        previous = ref
        addresses.append(ref)
        if n in (0, 2):
            assert isinstance(row, BlankOutputDelivery) and row.disposition == "withheld"
            assert (
                row.raw.byte_count == len(answers[n].encode())
                and row.check_reason == "blank_model_output"
            )
            assert len(row.gaps) == 1 and rows[0][1].outcome == "not_verifiable"
        else:
            assert isinstance(row, Delivery) and row.disposition == "released"
            assert row.delivered_answer.encode() == answers[n].encode()
        ordinary = await t.gate.reader.read(w.request(), t.task, ref)
        assert not hasattr(ordinary, "raw_answer")
        assert ordinary.delivered_answer == row.delivered_answer
        authorised = await t.gate.reader.read(w.request(), t.task, ref, raw=True)
        assert authorised.raw_answer == answers[n]
    assert await t.gate.reader.versions(w.request(), t.task) == tuple(addresses)
    async with transaction(w.database.store, w.ctx, False) as unit:
        data = await delivery_data(unit)
        assert set(await data.dependents(context_ref(t.package), "context")) == set(addresses)
        assert set(await data.dependents(t.package.items[0].evidence, "package")) == set(addresses)
        assert (await data.get(addresses[0])).raw_answer == ""
    with pytest.raises(StorageConflict):
        await t.gate.release(request, release(t, observations[0]))
    await w.install(
        permit("*"), permit("delivery.disposition", id="escalation", obligations=["escalate"])
    )
    ref, esc, _, _ = await publish(t, release(t, observations[0]))
    assert (
        esc.disposition == "escalated"
        and esc.previous.revision == ref.revision - 1
        and esc.delivered_answer is None
    )


async def test_mixed_answer_marks_and_reader_authority(world):
    w = world
    t = await scene(w)
    good = part(t)
    mixed = raw(
        good, part(t, value="different"), {"text": "unassessable café eaief.qualification/1#0#"}
    )
    observation = await observe(w, t.ctx, t.adapter, t.package, mixed)
    held = await publish(t, release(t, observation))
    assert held[1].disposition == "withheld" and held[1].raw_answer == mixed
    await w.install(
        permit("*"),
        permit("delivery.disposition", id="qualification", obligations=["qualify"]),
        destinations={t.ctx.destinations[t.adapter].resource.id: "restricted"},
    )
    ref, edited, assessed, _ = await publish(t, release(t, observation))
    assert edited.previous == held[0] and ref.revision == held[0].revision + 1
    assert edited.disposition == "qualified" and edited.raw_answer == mixed
    assert [json.loads(e.inserted)["mark"]["token"] for e in edited.edits] == [
        "eaief.qualification/1#1#"
    ] * 2
    assert json.loads(edited.delivered_answer)["parts"][0] == good
    for changed in (
        edited.delivered_answer.replace("North", "West"),
        mixed,
        edited.delivered_answer.replace("#1#", "#0#"),
    ):
        with pytest.raises(AssertionError):
            verify_delivery(revise(edited, delivered_answer=changed), assessed)
    verify_delivery(edited, assessed)
    await w.install(
        permit("*"), {"id": "restricted-raw", "effect": "forbid", "action": "delivery.raw.read"}
    )
    view = await t.gate.reader.read(w.request(), t.task, held[0], raw=True)
    assert (
        view.disposition == "withheld"
        and view.delivered_answer is None
        and not hasattr(view, "raw_answer")
    )
    for missing in (
        replace(ref, id=w.service.ids.new("dlv")),
        replace(ref, tenant=w.service.ids.new("ten")),
    ):
        with pytest.raises(MissingRecord, match="Delivery unavailable"):
            await t.gate.reader.read(w.request(), t.task, missing, raw=True)
    denied = {"id": "delivery-denied", "effect": "forbid", "action": "delivery.read"}
    await w.install(permit("*"), denied)
    with pytest.raises(MissingRecord, match="Delivery unavailable"):
        await t.gate.reader.read(w.request(), t.task, ref)
