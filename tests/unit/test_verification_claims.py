"""Independent byte, abstention, identity, order and plugin failure controls."""

import itertools
import json
from dataclasses import replace

import pytest

from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import Claim, ClaimAssessment, Evidence, StrategyVersion
from eaief.services.verification.answers import parse_answer
from eaief.services.verification.formats import select_pointer, tokens
from eaief.services.verification.verifiers import InstalledVerifier, combine, evaluate_plugins
from eaief.services.verification.witnesses import Witness, conflicting
from tests.storage.examples import context
from tests.unit.test_revision_digest import example_json

pytestmark = [
    pytest.mark.unit,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("claim-framing-and-checks"),
]


def test_utf8_spans_closed_parts_and_whole_answer_fallback():
    parts = [
        '{"text":"café 🪵"}',
        '{"claim":{"subjects":["a","b"],"predicate":"shape","kind":"record","value":false}}',
        '{"claim":{"subjects":["a","b"],"predicate":"shape","kind":"record","value":false,"extra":true}}',
        '{"text":"a","extra":"b"}',
    ]
    raw = (
        ' { "parts" : [\n   '
        + ", \t".join(parts)
        + ' ], "version" : 1, "format" : "eaief.claim-answer" }\n'
    )
    parsed = parse_answer(raw)
    assert (
        parsed.recognised
        and [raw.encode()[p.span.start : p.span.end].decode() for p in parsed.parts] == parts
    )
    assert parsed.parts[0].text == "café 🪵" and parsed.parts[1].declaration.value is False
    assert all(p.declaration is None for p in (parsed.parts[0], *parsed.parts[2:]))
    for invalid in [
        raw + "true",
        raw.replace('"version" : 1', '"version" : true'),
        raw.replace('"version" : 1', '"version":1,"version":1'),
        raw.replace('"value":false', '"value":false,"value":true'),
        raw.replace('"shape"', "NaN"),
        "",
        "  ",
        '{"version":1,"format":"eaief.claim-answer","parts":[]}',
    ]:
        result = parse_answer(invalid)
        assert not result.recognised and len(result.parts) == 1
        assert (result.parts[0].span.start, result.parts[0].span.end) == (0, len(invalid.encode()))


def test_pointers_keep_escaped_keys_and_do_not_accept_invalid_array_indexes():
    value = {"": {"a/b": [{"~1": 0}, False]}}
    assert select_pointer(value, "") is value
    assert select_pointer(value, "//a~1b/0/~01") == 0
    assert select_pointer(value, "//a~1b/1") is False
    for p in ("//a~1b/00", "//a~1b/-1", "//a~1b/2", "//a~1b/-", "~0", "/bad~", "/bad~3"):
        with pytest.raises(InvalidValue):
            select_pointer(value, p)
    assert tokens("/~01") == ("~1",)


def test_subject_selector_validates_array_element_type_at_registration():
    from eaief.model import JsonObject, RecordFormat
    from eaief.services.verification.formats import validate_format

    declaration = RecordFormat(
        name="Workshop report",
        version="1",
        type_id="report",
        type_version="1",
        type_revision=1,
        subjects="/record/parties",
        predicate="/record/question",
        conclusion="/record/value",
        status="/record/standing",
        authority="/authority",
        validity="/validity",
        ordered=True,
    )
    properties = dict(question={"type": "string"}, value={}, standing={"type": "string"})
    for leaf in ("string", "integer"):
        schema = JsonObject(
            {
                "type": "object",
                "$defs": {"Party": {"type": leaf}},
                "properties": properties
                | {"parties": {"type": "array", "items": {"$ref": "#/$defs/Party"}}},
            }
        )
        if leaf == "string":
            validate_format(declaration, schema)
        else:
            with pytest.raises(InvalidValue):
                validate_format(declaration, schema)


class Vote:
    def __init__(self, outcome):
        self.outcome = outcome

    async def extract(self, ctx, answer, package):
        return ()

    async def assess(self, ctx, claim, evidence):
        if self.outcome == "fault":
            raise RuntimeError("unavailable")
        if self.outcome == "timeout":
            raise TimeoutError()
        if self.outcome == "invalid":
            return None
        wire = json.loads(example_json(ClaimAssessment))
        wire.update(
            claim=dict(kind="other_registered", id=claim.id, tenant=claim.tenant, revision=1),
            tenant=claim.tenant,
            witnesses=[
                dict(kind="evidence", id=e.id, revision=e.revision, tenant=e.tenant)
                for e in evidence
            ],
            gap_witness=None,
            authoritative=True,
            identity_matches=True,
            final_in_force=True,
            conclusion_supported=self.outcome == "supported",
            outcome=self.outcome,
            competing_evidence=[],
        )
        return ClaimAssessment.model_validate_json(json.dumps(wire))


def voters(*names):
    return tuple(
        InstalledVerifier(
            StrategyVersion(name=n, version="1"), Vote(n), frozenset({"record"}), False, 1
        )
        for n in names
    )


@pytest.mark.anyio
async def test_every_verifier_order_keeps_failure_or_negative_beside_a_positive():
    ctx = context()
    evidence = Evidence.model_validate_json(example_json(Evidence))
    ref = Ref("evidence", evidence.id, evidence.revision, evidence.tenant)
    claim = Claim.model_validate_json(
        json.dumps(
            json.loads(example_json(Claim))
            | dict(
                proposition={"kind": "record", "value": False},
                subjects=["North", "South"],
                predicate="inspection",
            )
        )
    )
    witness = Witness(
        ref, evidence, claim.subjects, "Workshop", 1, False, "/result", True, True, True, True, True
    )
    other = replace(witness, reference=replace(ref, revision=ref.revision + 1), value=0)
    assert conflicting(claim, (witness, other)) == (other.reference,)
    assert conflicting(claim, (other,)) == (other.reference,)
    assert not conflicting(claim, (witness,))
    for names, expected in [
        (("supported", "fault", "unsupported"), "unsupported"),
        (("supported", "fault"), "not_verifiable"),
        (("supported", "timeout"), "not_verifiable"),
        (("supported", "invalid"), "not_verifiable"),
        (("supported", "contradicted"), "contradicted"),
        (("supported",), "supported"),
    ]:
        for order in itertools.permutations(names):
            results = await evaluate_plugins(ctx, claim, voters(*order), (witness,), True)
            assert [r.verifier.name for r in results] == list(order)
            assert all(r.applies for r in results)
            assert combine([r.outcome for r in results]) == expected
    mismatch = replace(voters("fault")[0], needs_format=True)
    (unrun,) = await evaluate_plugins(ctx, claim, [mismatch], (witness,), False)
    assert not unrun.applies and unrun.outcome is None and unrun.reasons[0].code == "inapplicable"


@pytest.mark.anyio
async def test_partial_extraction_keeps_unclaimed_bytes_and_ambiguous_spans_fail_closed():
    from eaief.model import ContextPackage
    from eaief.services.verification.extraction import extract

    ctx = context()
    package = ContextPackage.model_validate_json(example_json(ContextPackage))
    declared = json.loads(example_json(Claim)) | dict(
        subjects=["North", "South"],
        predicate="inspection",
        proposition={"kind": "record", "value": True},
        citations=[],
        source_spans=[],
    )

    class Extractor(Vote):
        async def extract(self, ctx, answer, package):
            return tuple(
                Claim.model_validate_json(json.dumps(declared | dict(span=dict(start=a, end=b))))
                for a, b in self.outcome
            )

    def config(spans):
        return (
            InstalledVerifier(
                StrategyVersion(name="sample", version="1"),
                Extractor(spans),
                frozenset({"record"}),
                False,
                1,
            ),
        )

    envelope = {
        "format": "eaief.claim-answer",
        "version": 1,
        "parts": [{"text": "First second third"}],
    }
    raw = json.dumps(envelope)
    for spans, expected in [
        ([(6, 12)], ["First ", "second", " third"]),
        ([(0, 5), (3, 8)], [json.dumps(envelope["parts"][0])]),
    ]:
        parts = await extract(ctx, raw, package, config(spans))
        assert [raw.encode()[p.span.start : p.span.end].decode() for p in parts] == expected
        if len(parts) == 3:
            assert [p.declared is not None for p in parts] == [False, True, False]
        else:
            assert parts[0].declared is None
    escaped = json.dumps(envelope | {"parts": [{"text": "First\nsecond"}]})
    (opaque,) = await extract(ctx, escaped, package, config([(6, 12)]))
    assert opaque.declared is None and opaque.reasons[0].code == "ambiguous_extraction_span"


@pytest.mark.anyio
async def test_installed_record_verifier_extracts_explicit_propositions_at_original_offsets():
    from eaief.model import ContextPackage
    from eaief.services.verification.verifiers import StructuredRecordVerifier

    package = ContextPackage.model_validate_json(example_json(ContextPackage))
    raw = json.dumps(
        {
            "format": "eaief.claim-answer",
            "version": 1,
            "parts": [
                {"text": "Pending inspection."},
                {
                    "claim": {
                        "kind": "record",
                        "subjects": ["A", "B"],
                        "predicate": "reading",
                        "value": False,
                    }
                },
            ],
        }
    )
    verifier = StructuredRecordVerifier()
    (claim,) = await verifier.extract(context(), raw, package)
    assert json.loads(raw.encode()[claim.span.start : claim.span.end])["claim"]["value"] is False
    assert claim.proposition.value is False and claim.subjects == ("A", "B")
    assert await verifier.extract(context(), "Unknown prose", package) == ()
