"""Resolve each delivered claim's references against both durable storage interfaces."""

from eaief.kernel.canonical import canonical_json
from eaief.model import (
    Claim,
    ClaimAssessment,
    Evidence,
    Gap,
    InformationObject,
    ModelInputRecord,
    ModelObservation,
    PolicyDecision,
    Requirement,
    Snapshot,
    Source,
    SufficiencyReport,
    Validation,
)
from eaief.ports.context_storage import context_data
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.source_storage import source_data


def source_binding(obj, snapshot, source, decision, evidence):
    address = obj.provenance.source
    assert (source.tenant, source.id, source.revision) == (
        address.tenant,
        address.id,
        address.revision,
    )
    assert snapshot.source == address
    assert decision.resource == address and decision.action == "source.ingest"
    assert decision.effect in ("permit", "permit_with_obligations")
    assert source.authority == evidence.authority


async def trace_delivery(unit, ref):
    async def load(model, address):
        assert address is not None
        value = await (await unit.repository(model)).get(address)
        assert (value.tenant, value.id, value.revision) == (
            address.tenant,
            address.id,
            address.revision,
        )
        return value

    data = await delivery_data(unit)
    stored = await data.get(ref)
    obs = await load(ModelObservation, stored.observation)
    assert obs.output == stored.raw_answer and obs.input_record == stored.input_record
    inp = await load(ModelInputRecord, obs.input_record)
    assert inp.context == stored.context
    ctx = await context_data(unit)
    package = await ctx.get(inp.context)
    assert package.task == stored.task
    assert (stored.input_record, stored.observation) in await ctx.inputs(inp.context)
    val = await load(Validation, stored.validation)
    assert val.target == stored.observation and val.disposition == stored.disposition
    for decision in (stored.decision, obs.egress_decision, package.egress_decision):
        assert (await load(PolicyDecision, decision)).effect in (
            "permit",
            "permit_with_obligations",
        )
    count = 0
    chains = []
    for slot in await data.claims(ref):
        claim = await load(Claim, slot.claim)
        result = await load(ClaimAssessment, slot.assessment)
        assert result.claim == slot.claim and claim.observation == stored.observation
        assert slot.outcome == result.outcome
        if not slot.present:
            continue
        count += 1
        assert slot.outcome == "supported" and claim.requirement in {
            a.requirement
            for a in (await load(SufficiencyReport, package.sufficiency_report)).assessments
        }
        await load(Requirement, claim.requirement)
        if result.gap_witness:
            gap = await load(Gap, result.gap_witness)
            assert (
                not result.witnesses
                and gap.task == stored.task
                and gap.requirement == claim.requirement
            )
            assert any(
                g.gap == claim.cited_gap == result.gap_witness
                and g.subjects == claim.subjects
                and g.reason == gap.reason
                for g in package.open_gaps
            )
            continue
        assert result.witnesses
        for witness in result.witnesses:
            evidence = await load(Evidence, witness)
            assert any(
                (i.evidence, i.object_ref) == (witness, evidence.object_ref) for i in package.items
            )
            obj = await load(InformationObject, evidence.object_ref)
            address = obj.provenance.snapshot
            header = await (await source_data(unit)).get(
                "source_views", obj.provenance.source.id, address.id
            )
            assert header is not None
            snapshot = Snapshot.model_validate_json(canonical_json(header.unpack()["snapshot"]))
            assert (snapshot.tenant, snapshot.id, snapshot.revision) == (
                address.tenant,
                address.id,
                address.revision,
            )
            source = await load(Source, obj.provenance.source)
            decision = await load(PolicyDecision, obj.provenance.access_decision)
            chain = (obj, snapshot, source, decision, evidence)
            source_binding(*chain)
            chains.append(chain)
    return count, chains
