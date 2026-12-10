"""Assess the stored answer and pinned evidence through the public verification entry point."""

import json
from copy import deepcopy
from dataclasses import asdict, replace

import pytest

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict
from eaief.model import ContextPackage, EvidenceSelector, RecordFormat, StrategyVersion
from eaief.model.context_address import context_ref
from eaief.services.requirements.store import reference
from eaief.services.verification import (
    Formats,
    FormatVersion,
    InstalledVerifier,
    ProfilePolicy,
    Verification,
)
from tests.acceptance.test_context_projection import command, service
from tests.catalog.examples import finding
from tests.contract.test_model_observation_recovery import EXCHANGE, MODEL, provider
from tests.requirements.examples import gate, register, requirement, source, spec, workshop
from tests.security.test_provider_transport import Keys, peer

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("stored-answer-assessment"),
]


async def test_stored_answer_is_assessed_from_the_exact_package_and_profile(world):
    w = world
    catalogue, gates = await workshop(w)
    context, adapter = await service(w, gates)
    context.destinations[adapter] = replace(context.destinations[adapter], model=MODEL)
    task = w.target("task", "tsk")
    s = spec(w)
    member = requirement(w)
    optional = requirement(w, predicate="calibration", priority="optional")
    draft = requirement(
        w,
        predicate="clearance",
        priority="optional",
        selector=EvidenceSelector(
            **(member.selector.model_dump() | {"predicate": "clearance", "record_status": "draft"})
        ),
    )
    profile = await register(w, gates, task, s, (member, optional, draft))
    await source(
        catalogue,
        {
            "No-objection finding": finding(s.subjects, "sealed"),
            "Final": finding(s.subjects, "clear", "draft") | {"predicate": "clearance"},
        },
        s.subjects,
        ("inspection", "clearance"),
    )
    catalogue.later()
    g = gate(w, task)
    report = await gates.evaluate(w.request(), g)
    package = await context.project(w.request(), command(w, task, g.stage, adapter))
    assert isinstance(package, ContextPackage)
    assert {i.evidence for i in package.items} == set(report.evidence)
    item = next(i for i in package.items if i.predicate == "inspection")
    draft_item = next(i for i in package.items if i.predicate == "clearance")
    gap = package.open_gaps[0]
    declaration = dict(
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
    formats = Formats(context.policy)
    fmt = RecordFormat(**declaration)
    register_request = w.request()
    address = await formats.register(register_request, fmt)
    assert await formats.register(register_request, fmt) == address
    with pytest.raises(StorageConflict):
        await formats.register(w.request(), RecordFormat(**(declaration | dict(ordered=False))))
    for bad in (
        {"subjects": "/record/predicate"},
        {"predicate": "/record/missing"},
        {"status": "/record/bad~2escape"},
        {"authority": "/record/status"},
    ):
        with pytest.raises(InvalidValue):
            await formats.register(
                w.request(), RecordFormat(**(declaration | bad | dict(version="2")))
            )
    identity = StrategyVersion(name="structured-record", version="1")
    verifier = InstalledVerifier.load(
        identity, frozenset({"record", "abstention"}), needs_format=True, timeout=2.0
    )
    policy = ProfilePolicy(
        StrategyVersion(name="review settings", version="1"),
        "routine",
        frozenset({reference(optional)}),
    )
    verification = Verification(
        context,
        (FormatVersion(fmt.name, fmt.version, address),),
        (verifier,),
        {(reference(profile), s.task_type): policy},
    )
    citation = dict(evidence=asdict(item.evidence), pointer="/conclusion")
    record = dict(
        kind="record",
        subjects=list(s.subjects),
        predicate="inspection",
        value="sealed",
        citations=[citation],
    )
    no_finding = dict(
        kind="abstention",
        subjects=list(s.subjects),
        predicate="calibration",
        value=None,
        gap=asdict(gap.gap),
    )
    outside = dict(
        citation, evidence=asdict(replace(item.evidence, revision=item.evidence.revision + 1))
    )
    examples = [
        ({"claim": record}, "supported"),
        ({"claim": record | dict(citations=[])}, "supported"),
        ({"claim": record | dict(value="opened")}, "contradicted"),
        ({"claim": record | dict(subjects=list(reversed(s.subjects)))}, "unsupported"),
        ({"claim": record | dict(citations=[outside])}, "unsupported"),
        ({"claim": record | dict(citations=[citation | dict(pointer="/status")])}, "unsupported"),
        ({"claim": no_finding}, "supported"),
        ({"claim": no_finding | dict(predicate="inspection")}, "contradicted"),
        ({"claim": no_finding | dict(gap=None)}, "unsupported"),
        ({"claim": record | dict(material=False)}, "not_verifiable"),
        ({"text": "A different procedure is planned."}, "not_verifiable"),
        (
            {
                "claim": record
                | dict(
                    predicate="clearance",
                    value="clear",
                    citations=[dict(evidence=asdict(draft_item.evidence), pointer="/conclusion")],
                )
            },
            "unsupported",
        ),
        ({"claim": no_finding | dict(subjects=list(reversed(s.subjects)))}, "unsupported"),
        ({"claim": no_finding | dict(subjects=[s.subjects[0], "West"])}, "unsupported"),
        ({"claim": record | dict(citations=[citation, outside])}, "unsupported"),
    ]
    raw = json.dumps(
        dict(format="eaief.claim-answer", version=1, parts=[v for v, _ in examples]),
        ensure_ascii=False,
    )
    async with peer() as (url, received, replies, _):
        model = provider(w, context.destinations[adapter].resource, url, Keys())
        model.context_inputs = context
        responses = [
            (raw, [o for _, o in examples]),
            ("", ["not_verifiable"]),
            ("   ", ["not_verifiable"]),
        ]
        for answer, outcomes in responses:
            reply = deepcopy(EXCHANGE["response"])
            reply["choices"][0]["message"]["content"] = answer
            replies.append((200, canonical_json(reply)))
            chunk = await model.complete_context(
                w.request(), task, g.stage, adapter, context_ref(package)
            )
            evaluated = await verification.assess(w.request(), task, chunk.observation)
            assert [a.outcome for _, a in evaluated.assessed] == outcomes
            assert (
                evaluated.complete
                and evaluated.risk == "routine"
                and evaluated.package == context_ref(package)
            )
            assert (
                evaluated.input_record
                == (await model.readback(w.request(), chunk.observation.id)).input_record
            )
            if answer == raw:
                for (claim, assessment), (part, _) in zip(
                    evaluated.assessed, examples, strict=True
                ):
                    assert json.loads(raw.encode()[claim.span.start : claim.span.end]) == part
                    assert (
                        claim.observation == chunk.observation and assessment.as_of == package.as_of
                    )
                stored_claim, stored_assessment = evaluated.assessed[6]
                assert not stored_claim.material and stored_assessment.gap_witness == gap.gap
                assert stored_assessment.identity_matches and stored_assessment.authoritative
                assert not stored_assessment.final_in_force and stored_assessment.witnesses == ()
                assert evaluated.assessed[9][0].material
                draft_assessment = evaluated.assessed[11][1]
                assert not draft_assessment.final_in_force and not draft_assessment.witnesses
                assert "not_final_in_force" in {r.code for r in draft_assessment.check_reasons}
                contrary = evaluated.assessed[2][1]
                assert contrary.competing_evidence == (item.evidence,)
                mixed = evaluated.assessed[-1][1]
                assert mixed.verifiers[0].outcome == "supported"
                assert "citation_unavailable" in {r.code for r in mixed.check_reasons}
                unordered = RecordFormat(**(declaration | dict(version="2", ordered=False)))
                unordered_digest = await formats.register(w.request(), unordered)
                symmetric = Verification(
                    context,
                    (FormatVersion(unordered.name, unordered.version, unordered_digest),),
                    (verifier,),
                )
                checked = await symmetric.assess(w.request(), task, chunk.observation)
                assert checked.assessed[3][1].outcome == "supported"
                assert checked.assessed[-3][1].gap_witness == gap.gap
                assert checked.assessed[-3][1].outcome == "supported"
                assert checked.assessed[-2][1].outcome == "unsupported"
                with pytest.raises(MissingRecord):
                    await verification.assess(
                        w.request(), w.target("task", "tsk"), chunk.observation
                    )
                with pytest.raises(MissingRecord):
                    await verification.assess(
                        w.request(), task, replace(chunk.observation, revision=1)
                    )
            else:
                ((claim, assessment),) = evaluated.assessed
                assert claim.material and (claim.span.start, claim.span.end) == (
                    0,
                    len(answer.encode()),
                )
                assert "blank_model_output" in [r.code for r in assessment.check_reasons]
        assert len(received) == len(responses)
