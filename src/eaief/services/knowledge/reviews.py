"""Resolve current evidence and stage-specific human votes under the publication writer."""

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Literal

from pydantic import JsonValue

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    Claim,
    ClaimAssessment,
    JsonObject,
    KnowledgeItem,
    KnowledgeReview,
    PolicyDecision,
    ReasoningCertificate,
    RecordKnowledgeReview,
    Source,
    SourceState,
    StrategyVersion,
    Validation,
    Value,
    VerificationProcedure,
)
from eaief.model import KnowledgeState as State
from eaief.model.base import Positive, Text
from eaief.ports import SecurityUnit
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.source_storage import source_data
from eaief.services.catalog.witnesses import (
    Audience,
    BoundWitness,
    audience,
    authorized,
    bound_witness,
    in_span,
)
from eaief.services.sources.objects import object_head

from .records import ReviewRefusal, Writer, ref


class Duty(Value):
    roles: tuple[Text, ...]
    quorum: Positive
    exclude: tuple[Literal["author", "verified", "accepted"], ...]
    require_assessment: bool


class Rule(Value):
    knowledge_class: Text
    profile: StrategyVersion
    verified: Duty
    accepted: Duty
    active: Duty
    on_supersession: Literal["flag", "quarantine"] = "quarantine"

    def duty(self, destination: State) -> Duty:
        return {
            State.VERIFIED: self.verified,
            State.ACCEPTED: self.accepted,
            State.ACTIVE: self.active,
        }[destination]


class KnowledgeRules(Value):
    """Tenant configuration supplied at composition. Unknown classes fail closed."""

    classes: tuple[Rule, ...]
    default_class: Text
    default_scope: Text
    derivation_depth: Positive = 8

    def rule(self, name: str | None) -> Rule:
        matches = [r for r in self.classes if r.knowledge_class == name]
        if len(matches) != 1:
            raise PolicyDenied("Missing or ambiguous knowledge policy.")
        return matches[0]


def distinct(refs: tuple[Ref, ...]) -> tuple[Ref, ...]:
    if len({r.id for r in refs}) != len(refs):
        raise InvalidValue("Duplicate or conflicting support references.")
    return tuple(sorted(refs, key=lambda r: (r.kind, r.id, r.revision)))


async def usable(unit: SecurityUnit, view: Audience, key: Ref, now: datetime) -> BoundWitness:
    """The witness as knowledge may rest on it now: final, current, authorised and in force."""
    witness = await bound_witness(unit, view, key, now)
    e, obj = witness.evidence, witness.obj
    source = obj.provenance.source
    head = await object_head(await source_data(unit), source, obj.provenance.locator)
    latest = (await (await unit.repository(Source)).history(source.id))[-1]
    if (
        not e.is_final
        or witness.superseded
        or not authorized(e)
        or latest.state != SourceState.ACTIVE
        or head is None
        or head.deleted
        or head.withheld
        or head.object_ref != e.object_ref
        or any(
            not in_span(v.valid_from, v.valid_until, now)
            or not in_span(v.recorded_at, v.superseded_at, now)
            for v in (e.validity, obj.validity)
        )
    ):
        raise MissingRecord("Evidence is no longer available.")
    return witness


async def commitment(w: Writer, item: KnowledgeItem, ctx: RequestContext) -> tuple[str, set[Ref]]:
    """Include immutable support commitments while excluding every lifecycle field."""
    if (
        not item.scope
        or not item.series
        or not item.knowledge_class
        or not item.valid_from
        or not in_span(item.valid_from, item.valid_until, w.now)
    ):
        raise InvalidValue("Knowledge needs a current interval, series, class and scope.")
    claim = await (await w.unit.repository(Claim)).get(item.claim)
    if not item.evidence or distinct(item.evidence) != distinct(claim.citations):
        raise InvalidValue("Support must match the cited evidence.")
    distinct((item.claim, *item.evidence, *item.dependencies))
    view = await audience(w.unit, ctx, w.decision.policy_epoch)
    support = {item.claim, *item.evidence, *item.dependencies}
    evidence: list[JsonValue] = []
    for key in distinct(item.evidence):
        witness = await usable(w.unit, view, key, w.now)
        e = witness.evidence
        # A record about other subjects supports nothing here, whatever it concludes (case 041).
        # Whether it carries the conclusion stays with the reviewers and the delivery check.
        if claim.subjects and e.subjects and not set(claim.subjects) <= set(e.subjects):
            raise InvalidValue("Support must match the cited evidence.")
        support.update((witness.obj.provenance.source, e.object_ref))
        evidence.append([asdict(key), e.digest])
    dependencies: list[JsonValue] = []
    for key in distinct(item.dependencies):
        parent = await (await w.unit.repository(KnowledgeItem)).get(key)
        if (
            parent.state != State.ACTIVE
            or not parent.content_digest
            or not parent.scope
            or not parent.series
            or await (await knowledge_data(w.unit)).active(parent.scope, parent.series) != key
        ):
            raise MissingRecord("Knowledge dependency is no longer active.")
        dependencies.append([asdict(key), parent.content_digest])
    return digest(
        {
            "version": "knowledge.v1",
            "tenant": item.tenant,
            "series": item.series,
            "scope": item.scope,
            "class": item.knowledge_class,
            "interval": item.model_dump(mode="json", include={"valid_from", "valid_until"}),
            "claim": [asdict(item.claim), claim.digest],
            "evidence": evidence,
            "dependencies": dependencies,
        }
    ), support


async def proofs(w: Writer, item: KnowledgeItem, keys: tuple[Ref, ...], required: bool) -> None:
    """A certificate must identify a stored procedure and an exact supported result."""
    assessed = False
    for key in distinct(keys):
        if key.kind == "certificate":
            cert = await (await w.unit.repository(ReasoningCertificate)).get(key)
            proc = await (await w.unit.repository(VerificationProcedure)).get(cert.procedure)
            envelope = cert.replay_inputs.unpack() if cert.replay_inputs else {}
            inputs = envelope.get("inputs")
            if (
                not cert.method
                or cert.method != proc.method
                or cert.parameters_digest != digest(proc.parameters.unpack())
                or cert.counterevidence
                or item.claim not in cert.premises
                or not set(item.evidence) <= set(cert.premises)
                or envelope.get("result") != asdict(cert.result)
                or envelope.get("parameters") != proc.parameters.unpack()
                or not isinstance(inputs, dict)
                or inputs.get("claim")
                != (await (await w.unit.repository(Claim)).get(item.claim)).model_dump(mode="json")
            ):
                raise InvalidValue("Certificate is not for this claim and evidence.")
            key = cert.result
        if key.kind == "validation":
            result = await (await w.unit.repository(Validation)).get(key)
            if (
                result.target != item.claim
                or result.outcome != "passed"
                or distinct(result.evidence) != distinct(item.evidence)
            ):
                raise InvalidValue("Validation is not for this claim and evidence.")
        else:
            check = await (await w.unit.repository(ClaimAssessment)).get(key)
            if (
                check.claim != item.claim
                or check.outcome != "supported"
                or distinct(check.witnesses) != distinct(item.evidence)
            ):
                raise InvalidValue("Assessment is not for this claim and evidence.")
            assessed = True
    if required and not assessed:
        raise InvalidValue("A matching supported assessment is required.")


STAGES = (
    (State.CANDIDATE, State.VERIFIED),
    (State.VERIFIED, State.ACCEPTED),
    (State.ACCEPTED, State.ACTIVE),
)


@dataclass(frozen=True)
class ReviewResult:
    """The counted approvals and the audit-only exclusions for one transition."""

    approvals: tuple[Ref, ...]
    disregarded: list[JsonValue]


def _reviewer(ctx: RequestContext, principal: str) -> RequestContext:
    # A continuation belongs to its requester alone. Resolve each vote from storage.
    return RequestContext(
        ctx.tenant,
        principal,
        frozenset(),
        {},
        ctx.purpose,
        ctx.request_id,
        ctx.trace_id,
        ctx.control_mode,
    )


async def eligible(
    w: Writer,
    ctx: RequestContext,
    duty: Duty,
    participants: dict[str, set[str]],
    item: KnowledgeItem,
    stage: State,
) -> None:
    caller = (await audience(w.unit, ctx)).caller
    if (
        caller.attributes.get("principal_kind") != "human"
        or caller.roles.isdisjoint(duty.roles)
        or any(caller.principal in participants.get(group, set()) for group in duty.exclude)
    ):
        raise PolicyDenied(f"Caller is ineligible for {stage.value}.")
    address, _ = await commitment(w, item, caller)
    if address != item.content_digest:
        raise StorageConflict("The reviewed content changed.")


async def reviews(
    w: Writer,
    history: tuple[KnowledgeItem, ...],
    destination: State,
    rule: Rule,
    *,
    recording: bool = False,
) -> ReviewResult:
    """Revisit every earlier destination. Only the latest recorded vote of each person counts."""
    current = history[-1]
    claim = await (await w.unit.repository(Claim)).get(current.claim)
    persons = {"author": {history[0].created_by, claim.created_by}}
    data = await knowledge_data(w.unit)
    state = await w.unit.security()
    approved = []
    ignored: list[JsonValue] = []
    # Support lost for everyone is refused as missing before any vote is counted. A voter's
    # own MissingRecord below then means that voter alone cannot see the support.
    await commitment(w, current, (await audience(w.unit, w.ctx)).caller)
    for previous, stage in STAGES:
        item = next((r for r in history if r.state == previous), None)
        if item is None or not item.content_digest or item.content_digest != current.content_digest:
            raise StorageConflict("Missing reviewed stage.")
        duty = rule.duty(stage)
        if stage == destination:
            await eligible(w, w.ctx, duty, persons, item, stage)
            if recording:
                return ReviewResult((), ignored)
        votes = await data.votes(ref(item), item.content_digest, stage.value)
        voters: set[str] = set()
        recorded: set[str] = set()
        denied = False
        for key in votes:
            vote = await (await w.unit.repository(KnowledgeReview)).get(key)
            index = digest([asdict(ref(item)), stage.value, vote.reviewer])
            latest = await state.get("knowledge-vote", index)
            if latest is None:
                raise StorageConflict("Review lacks an authenticated receipt.")
            if latest.unpack()["id"] != key.id:
                continue
            decision = await (await w.unit.repository(PolicyDecision)).get(vote.policy)
            if (
                vote.created_by != vote.reviewer
                or vote.destination != stage
                or vote.item != ref(item)
                or vote.content_digest != item.content_digest
                or vote.decision not in ("approve", "deny")
                or decision.principal != vote.reviewer
                or decision.resource != vote.item
                or decision.action != "knowledge.review"
                or decision.effect != "permit"
                or latest.unpack()["digest"] != vote.digest
            ):
                raise PolicyDenied("Review is not bound to this transition.")
            if vote.decision == "approve":
                recorded.add(vote.reviewer)
            ctx = _reviewer(w.ctx, vote.reviewer)
            allowed = await w.policy.eligible(w.unit, ctx, decision.action, vote.item)
            if allowed:
                try:
                    await eligible(w, ctx, duty, persons, item, stage)
                except (PolicyDenied, MissingRecord):
                    allowed = False
            if not allowed:
                ignored.append(
                    {
                        "review": asdict(key),
                        "reviewer": vote.reviewer,
                        "decision": vote.decision,
                        "stage": stage.value,
                    }
                )
                continue
            if vote.decision == "deny":
                denied = True
                continue
            await proofs(w, item, vote.proofs, duty.require_assessment)
            voters.add(vote.reviewer)
            approved.append(key)
        if denied:
            raise ReviewRefusal(f"Eligible denial stands at {stage.value}.", ignored)
        if len(voters) < duty.quorum:
            raise ReviewRefusal(f"Review quorum not met at {stage.value}.", ignored)
        if stage == destination:
            if w.ctx.principal not in voters:
                raise ReviewRefusal("The promoter must have reviewed this destination.", ignored)
            return ReviewResult(tuple(approved), ignored)
        # Passed stages cannot receive later votes. Preserve their original separation of duties.
        promoted = next((r for r in history if r.state == stage), None)
        if promoted is None or promoted.created_by not in recorded:
            raise PolicyDenied("The earlier promotion is unbound.")
        persons[stage.value] = recorded
    raise InvalidValue("No review path for this state.")


async def record(
    w: Writer, history: tuple[KnowledgeItem, ...], command: RecordKnowledgeReview, rule: Rule
) -> Ref:
    item = history[-1]
    if (
        (item.state, command.destination) not in STAGES
        or command.content_digest != item.content_digest
        or command.decision not in ("approve", "deny")
    ):
        raise InvalidValue("Review does not match the next promotion.")
    await reviews(w, history, command.destination, rule, recording=True)
    await proofs(
        w,
        item,
        command.proofs,
        command.decision == "approve" and rule.duty(command.destination).require_assessment,
    )
    vote = KnowledgeReview(
        **w.envelope("krv"),
        item=command.item,
        destination=command.destination,
        reviewer=w.ctx.principal,
        content_digest=command.content_digest,
        decision=command.decision,
        proofs=command.proofs,
        policy=ref(w.decision),
    )
    key = await w.append(vote)
    await (await knowledge_data(w.unit)).record_review(vote)
    index = digest([asdict(command.item), command.destination.value, vote.reviewer])
    await (await w.unit.security()).put(
        "knowledge-vote", index, JsonObject({"id": vote.id, "digest": vote.digest})
    )
    return key
