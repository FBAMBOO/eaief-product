"""Bind replayable procedure inputs and parameters to immutable observed outcomes."""

from dataclasses import asdict
from datetime import datetime
from typing import Literal, TypedDict

from pydantic import JsonValue

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import (
    Claim,
    ClaimAssessment,
    JsonObject,
    ReasoningCertificate,
    Revision,
    StrategyVersion,
    Validation,
    VerificationProcedure,
)
from eaief.model.verification import Outcome
from eaief.ports import SecurityUnit
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import reference

from .service import AssessmentBasis, Evaluation

CORE = StrategyVersion(name="eaief.claim-assessment", version="1")
GATE = StrategyVersion(name="eaief.delivery", version="1")


def target(row: Revision) -> Ref:
    return Ref(
        "certificate" if isinstance(row, ReasoningCertificate) else reference(row).kind,
        row.id,
        row.revision,
        row.tenant,
    )


class Metadata(TypedDict):
    id: str
    revision: int
    tenant: str
    created_at: datetime
    created_by: str


def metadata(policy: Enforcement, ctx: RequestContext, prefix: str) -> Metadata:
    return dict(
        id=policy.ids.new(prefix),
        revision=1,
        tenant=ctx.tenant,
        created_at=policy.clock.now(),
        created_by=ctx.principal,
    )


def validation_outcome(outcome: Outcome) -> Literal["passed", "failed", "unknown"]:
    if outcome == "supported":
        return "passed"
    return "unknown" if outcome == "not_verifiable" else "failed"


async def certify(
    unit: SecurityUnit,
    policy: Enforcement,
    ctx: RequestContext,
    method: StrategyVersion,
    parameters: JsonObject,
    premises: tuple[Ref, ...],
    counter: tuple[Ref, ...],
    result: Ref,
    inputs: JsonObject,
) -> Ref:
    state = await unit.security()
    param_digest = digest(parameters.unpack())
    key = digest([method.model_dump(mode="json"), param_digest])
    entry = await state.get("verification-procedure", key)
    repo = await unit.repository(VerificationProcedure)
    if entry is None:
        proc = VerificationProcedure(
            **metadata(policy, ctx, "prc"), method=method, parameters=parameters
        )
        await repo.append(proc, 0)
        await state.put("verification-procedure", key, JsonObject(asdict(target(proc))))
    else:
        proc = await repo.get(Ref("other_registered", str(entry.unpack()["id"]), 1, ctx.tenant))
        if proc.method != method or proc.parameters != parameters:
            raise StorageIntegrity("The recorded verification procedure changed.")
    envelope = JsonObject(
        {"inputs": inputs.unpack(), "parameters": parameters.unpack(), "result": asdict(result)}
    )
    certificate = ReasoningCertificate(
        **metadata(policy, ctx, "crt"),
        premises=tuple(dict.fromkeys(premises)),
        counterevidence=counter,
        procedure=target(proc),
        parameters_digest=param_digest,
        result=result,
        method=method,
        replay_inputs=envelope,
    )
    await (await unit.repository(ReasoningCertificate)).append(certificate, 0)
    return target(certificate)


async def claim_certificates(
    unit: SecurityUnit,
    policy: Enforcement,
    ctx: RequestContext,
    basis: AssessmentBasis,
    evaluation: Evaluation,
    claim: Claim,
    assessment: ClaimAssessment,
) -> tuple[Ref, ...]:
    result = []
    premise = (evaluation.observation, evaluation.input_record, evaluation.package, target(claim))
    documents: list[JsonValue] = []
    for ref, w in basis.rows.items():
        documents.append(
            {
                "ref": asdict(ref),
                "record": w.evidence.model_dump(mode="json"),
                "roles": list(w.subjects),
                "value": w.value,
                "pointer": w.pointer,
                "ordered": w.ordered,
                "fits": w.fits,
                "captured": w.captured,
                "standing": list(w.standing),
                "registered_scope": w.source_authorized,
                "type": w.type_id,
                "type_revision": w.type_revision,
            }
        )
    requirement = next((r for r in basis.requirements if reference(r) == claim.requirement), None)
    params = JsonObject(
        {
            "formats": [f.model_dump(mode="json") for f in basis.formats],
            "time": assessment.model_dump(mode="json", include={"as_of", "known_at"}),
            "methods": [v.verifier.model_dump(mode="json") for v in assessment.verifiers],
        }
    )
    checks: dict[str, JsonValue] = {
        "claim": claim.model_dump(mode="json"),
        "records": documents,
        "requirement": requirement.model_dump(mode="json") if requirement else None,
        "confirmed_gaps": [asdict(ref) for ref in sorted(basis.gaps, key=lambda x: x.id)],
        "package_gaps": [g.model_dump(mode="json") for g in basis.source.package.open_gaps]
        if basis.source.package
        else [],
        "complete": evaluation.complete,
        "available": basis.source.package is not None
        and basis.source.package.as_of is not None
        and basis.source.package.known_at is not None,
        "votes": [v.model_dump(mode="json") for v in assessment.verifiers],
        "checks": [r.model_dump(mode="json") for r in assessment.check_reasons],
        "outcome": assessment.outcome,
    }
    for vote in assessment.verifiers:
        if vote.outcome is None:
            continue
        observed = Validation(
            **metadata(policy, ctx, "val"),
            target=target(claim),
            outcome=validation_outcome(vote.outcome),
            evidence=assessment.witnesses,
            detail=vote.outcome,
        )
        await (await unit.repository(Validation)).append(observed, 0)
        trace = evaluation.traces.get(claim.id, {}).get(vote.verifier.name)
        facts = JsonObject(
            {
                "claim": claim.model_dump(mode="json"),
                "trace": trace.unpack() if trace else None,
                "reasons": [r.model_dump(mode="json") for r in vote.reasons],
                "outcome": vote.outcome,
            }
        )
        extra: tuple[Ref, ...] = ()
        if trace and isinstance(item := trace.unpack().get("observation"), dict):
            extra = (
                Ref("model_observation", str(item["id"]), int(str(item["revision"])), ctx.tenant),
            )
        if trace and isinstance(problem := trace.unpack().get("admission_problem"), dict):
            if isinstance(identifier := problem.get("decision"), str):
                extra += (Ref("policy_decision", identifier, 1, ctx.tenant),)
        result.append(
            await certify(
                unit,
                policy,
                ctx,
                vote.verifier,
                params,
                (*premise, *assessment.witnesses, *extra),
                assessment.competing_evidence,
                target(observed),
                facts,
            )
        )
    result.append(
        await certify(
            unit,
            policy,
            ctx,
            CORE,
            params,
            (*premise, *basis.rows, *result),
            assessment.competing_evidence,
            target(assessment),
            JsonObject(checks),
        )
    )
    return tuple(result)
