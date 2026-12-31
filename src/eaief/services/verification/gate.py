"""Publish an immutable delivery from the stored observation. Return only its address."""

from dataclasses import asdict, dataclass

from pydantic import TypeAdapter

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    SnapshotConflict,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    AbsentClaim,
    BlankAnswer,
    BlankOutputDelivery,
    CheckReason,
    Claim,
    ClaimAssessment,
    ClaimPresence,
    Delivery,
    Event,
    IdempotencyEntry,
    JsonObject,
    KnowledgeItem,
    KnowledgeState,
    PolicyDecision,
    ReleaseResult,
    RevisionNotice,
    Validation,
)
from eaief.model.information import Classification
from eaief.model.verification import Disposition, blank_output
from eaief.ports import SecurityUnit, transaction
from eaief.ports.context_storage import context_data
from eaief.ports.delivery_storage import Decision, Dependency, StoredClaim, delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.source_manifest import byte_address
from eaief.services.policy.enforcement import authority
from eaief.services.requirements.intake import require_task
from eaief.services.task_knowledge import require_current

from .certificates import GATE, certify, claim_certificates, metadata, target
from .qualification import MARKING, Qualified, qualify
from .read import DeliveryReader, address
from .service import AssessmentBasis, Evaluation, Verification
from .verifiers import reason


@dataclass(frozen=True)
class Choice:
    disposition: Disposition
    reason: CheckReason
    decision: PolicyDecision
    edits: Qualified | None


async def relied_on(unit: SecurityUnit, task: Ref, delivery: Ref) -> None:
    """Record the exact knowledge revisions the task used as the delivery's own (229.32).

    A use the task made before a stop of the item no longer counts: the stop held this release
    until the task was re-evaluated, and a revision that is no longer the active one cannot have
    been used again since.
    """
    data = await knowledge_data(unit)
    repo = await unit.repository(KnowledgeItem)
    used = set()
    for item in await data.relied(task.kind, task.id):
        if (await repo.history(item.id))[-1].state == KnowledgeState.ACTIVE:
            used.add(item)
    if used:
        await data.link(used, delivery)


async def confirm(unit: SecurityUnit, ctx: RequestContext, permit: PolicyDecision) -> None:
    current = await authority(unit, ctx)
    if current.address != permit.policy_epoch or current.caller is None:
        raise SnapshotConflict("Delivery authority changed.")
    if permit.effect != "deny":
        binding = await (await unit.security()).get("identity-decision", permit.id)
        if binding is None or binding.unpack().get("binding") != current.binding:
            raise SnapshotConflict("The delivery principal binding changed.")


class DeliveryGate:
    def __init__(self, verification: Verification):
        self.verification = verification
        self.policy = verification.context.policy
        self.reader = DeliveryReader(verification.context)

    async def _choose(
        self,
        ctx: RequestContext,
        task: Ref,
        raw: str,
        basis: AssessmentBasis,
        evaluated: Evaluation,
    ) -> Choice:
        material = [a.outcome for c, a in evaluated.assessed if c.material]
        any_support = any(a.outcome == "supported" for _, a in evaluated.assessed)
        usable = evaluated.complete and basis.source.package is not None and not blank_output(raw)
        releasable = usable and any_support and all(o == "supported" for o in material)
        mixed = qualify(raw, evaluated.assessed) if usable and not releasable else None
        call = basis.source.observation.call
        attrs = JsonObject(
            {
                "classification": call.classification if call else None,
                "task_type": basis.profile.task_type if basis.profile else None,
                "profile": asdict(target(basis.profile)) if basis.profile else None,
                "risk": evaluated.risk,
                "risk_policy": evaluated.policy_revision.model_dump(mode="json")
                if evaluated.policy_revision
                else None,
                "outcomes": [*sorted(material)],
                "failures": [
                    *sorted(
                        {
                            r.code
                            for _, a in evaluated.assessed
                            if a.outcome != "supported"
                            for r in a.check_reasons
                        }
                    )
                ],
                "releasable": releasable,
                "qualifiable": mixed is not None,
            }
        )
        try:
            decision = await self.policy.enforce(
                ctx,
                "delivery.disposition",
                task,
                attributes=attrs,
                supported=frozenset({"qualify", "escalate", "withhold"}),
                bind_identity=True,
            )
        except PolicyDenied as denial:
            if denial.decision is None:
                raise
            async with transaction(self.policy.store, ctx, write=False) as unit:
                decision = await (await unit.repository(PolicyDecision)).get(
                    Ref("policy_decision", denial.decision, 1, ctx.tenant)
                )
        if decision.effect != "deny":
            obligations = set(decision.obligations)
            if obligations == {"escalate"}:
                return Choice("escalated", reason("policy", "escalation_required"), decision, None)
            if not obligations and releasable:
                return Choice(
                    "released", reason("support", "material_claims_supported"), decision, None
                )
            if obligations == {"qualify"} and mixed is not None and evaluated.risk is not None:
                return Choice(
                    "qualified", reason("policy", "qualification_authorised"), decision, mixed
                )
        return Choice("withheld", reason("policy", "answer_withheld"), decision, None)

    @staticmethod
    async def _prior(unit: SecurityUnit, keys: tuple[str, ...], fingerprint: str) -> Ref | None:
        bindings = await unit.idempotency("delivery.publish")
        prior = None
        for key in keys:
            bound = await bindings.lookup(key)
            if bound is not None:
                if bound.fingerprint != fingerprint or (prior and prior != bound.result):
                    raise StorageConflict("The delivery request already has different inputs.")
                prior = bound.result
        return prior

    @staticmethod
    async def _bind(unit: SecurityUnit, keys: tuple[str, ...], fingerprint: str, ref: Ref) -> None:
        bindings = await unit.idempotency("delivery.publish")
        for key in keys:
            await bindings.bind(IdempotencyEntry(key=key, fingerprint=fingerprint, result=ref))

    async def release(self, ctx: RequestContext, command: ReleaseResult) -> Ref:
        require_task(ctx, command.task)
        if (
            command.tenant != ctx.tenant
            or command.created_by != ctx.principal
            or command.result.tenant != ctx.tenant
            or command.result.kind != "model_observation"
        ):
            raise InvalidValue("Bind the delivery command to a local task and observation.")
        keys = (
            digest(["request", ctx.principal, ctx.request_id]),
            digest(["command", ctx.principal, command.idempotency_key]),
        )
        fingerprint = digest(
            [
                asdict(command.task),
                asdict(command.result),
                [asdict(r) for r in command.validations],
                ctx.purpose,
            ]
        )
        write = await self.policy.enforce(ctx, "delivery.write", command.task, bind_identity=True)
        async with transaction(self.policy.store, ctx) as unit:
            await confirm(unit, ctx, write)
            prior = await self._prior(unit, keys, fingerprint)
            if prior is not None:
                await self._bind(unit, keys, fingerprint, prior)
                return prior
            if command.validations:
                data = await delivery_data(unit)
                valid = set()
                for ref in await data.dependents(command.result, "observation"):
                    earlier = await data.get(ref)
                    if earlier.task == command.task:
                        valid.add(earlier.validation)
                if not set(command.validations) <= valid:
                    raise InvalidValue(
                        "The supplied validations do not belong to this stored result."
                    )
        collect = await self.verification.prepare(ctx, command.task, command.result, withholds=True)
        async with transaction(self.policy.store, ctx, write=False) as unit:
            basis = await collect(unit)
        raw = basis.source.observation.output
        if raw is None:
            raise MissingRecord("The stored observation has no answer.")
        evaluated = await self.verification._evaluate(ctx, command.result, basis)
        choice = await self._choose(ctx, command.task, raw, basis, evaluated)
        async with transaction(self.policy.store, ctx) as unit:
            await confirm(unit, ctx, write)
            prior = await self._prior(unit, keys, fingerprint)
            if prior is not None:
                await self._bind(unit, keys, fingerprint, prior)
                return prior
            await confirm(unit, ctx, choice.decision)
            await require_current(unit, command.task)
            current = await collect(unit)
            if current != basis or current.source.observation.output != raw:
                raise SnapshotConflict("The stored verification inputs changed before delivery.")
            row = await self._publish(unit, ctx, command, current, evaluated, choice, keys[0])
            ref = address(row)
            await relied_on(unit, command.task, ref)
            await self._bind(unit, keys, fingerprint, ref)
            await self.policy.change_record(
                unit,
                ctx,
                write,
                JsonObject({"delivery": asdict(ref), "disposition": row.disposition}),
            )
            return ref

    async def _publish(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        command: ReleaseResult,
        basis: AssessmentBasis,
        evaluated: Evaluation,
        choice: Choice,
        key: str,
    ) -> Decision:
        source = basis.source
        observed = source.observation
        raw = observed.output
        if observed.call is None or observed.call.classification is None or raw is None:
            raise MissingRecord("No classified answer is available for delivery.")
        report = basis.source.package.sufficiency_report if basis.source.package else None
        failed = [c for c, a in evaluated.assessed if c.material and a.outcome != "supported"]
        gaps: tuple[Ref, ...] = ()
        if choice.disposition == "withheld":
            gaps = await self.verification.context.requirements.verification_gaps(
                unit,
                ctx,
                command.task,
                tuple(c.requirement for c in failed if c.requirement),
                unassigned=any(c.requirement is None for c in failed),
                supported=frozenset(
                    c.requirement
                    for c, a in evaluated.assessed
                    if c.requirement and a.outcome == "supported"
                ),
                report=report,
            )
        data = await delivery_data(unit)
        previous = await data.head(command.task)
        doc = metadata(self.policy, ctx, "dlv")
        if previous:
            doc["id"] = previous.id
            doc["revision"] = previous.revision + 1
        deliver_ref = Ref("other_registered", doc["id"], doc["revision"], ctx.tenant)
        snapshots = await (await context_data(unit)).snapshot(evaluated.package)
        parents = {
            Dependency("context", evaluated.package),
            Dependency("observation", evaluated.observation),
        }
        for segment in snapshots.segments:
            parents.add(Dependency("package", segment.evidence))
            parents.add(Dependency("source_object", segment.object_ref))
        all_certs: list[Ref] = []
        indexed = []
        for claim, assessment in evaluated.assessed:
            await (await unit.repository(Claim)).append(claim, 0)
            await (await unit.repository(ClaimAssessment)).append(assessment, 0)
            all_certs.extend(
                await claim_certificates(
                    unit, self.policy, ctx, basis, evaluated, claim, assessment
                )
            )
            claim_address = target(claim)
            present = choice.disposition == "released" or (
                choice.edits is not None and claim_address in choice.edits.present
            )
            indexed.append(
                StoredClaim(
                    claim_address, target(assessment), assessment.outcome, claim.material, present
                )
            )
            for witness in assessment.witnesses:
                parents.add(Dependency("witness", witness, claim.id))
        assessment_refs = tuple(i.assessment for i in indexed)
        validation_meta = metadata(self.policy, ctx, "val")
        validation_ref = Ref("validation", validation_meta["id"], 1, ctx.tenant)
        all_certs.append(
            await certify(
                unit,
                self.policy,
                ctx,
                GATE,
                JsonObject(
                    {
                        "risk": evaluated.risk,
                        "policy": evaluated.policy_revision.model_dump(mode="json")
                        if evaluated.policy_revision
                        else None,
                    }
                ),
                (
                    evaluated.observation,
                    evaluated.input_record,
                    evaluated.package,
                    *assessment_refs,
                    Ref(
                        "policy_decision", choice.decision.id, choice.decision.revision, ctx.tenant
                    ),
                ),
                (),
                validation_ref,
                JsonObject(
                    {
                        "raw_answer": raw,
                        "assessments": [
                            {
                                "outcome": a.outcome,
                                "material": c.material,
                                "span": c.span.model_dump(mode="json") if c.span else None,
                            }
                            for c, a in evaluated.assessed
                        ],
                        "complete": evaluated.complete,
                        "package_available": basis.source.package is not None,
                        "blank": blank_output(raw),
                        "decision": choice.decision.model_dump(mode="json"),
                        "qualifiable": bool(qualify(raw, evaluated.assessed)),
                        "disposition": choice.disposition,
                    }
                ),
            )
        )
        validation = Validation(
            **validation_meta,
            target=command.result,
            outcome="passed"
            if choice.disposition == "released"
            else "failed"
            if failed
            else "unknown",
            evidence=tuple(
                sorted(
                    {p.parent for p in parents if p.role == "witness"},
                    key=lambda r: (r.id, r.revision),
                )
            ),
            detail=choice.reason.code,
            assessments=assessment_refs,
            certificates=tuple(all_certs),
            disposition=choice.disposition,
        )
        await (await unit.repository(Validation)).append(validation, 0)
        decision_ref = Ref(
            "policy_decision", choice.decision.id, choice.decision.revision, ctx.tenant
        )
        presence = tuple(
            ClaimPresence(claim=i.claim, assessment=i.assessment, present=i.present)
            for i in indexed
        )
        row: Decision
        if blank_output(raw):
            if choice.disposition not in ("withheld", "escalated") or not any(
                i.material and i.outcome == "not_verifiable" and not i.present for i in indexed
            ):
                raise StorageIntegrity("A blank decision needs an unverified material assessment.")
            measured = BlankAnswer(
                raw_answer=raw, byte_count=len(raw.encode()), raw_digest=byte_address(raw.encode())
            )
            row = BlankOutputDelivery(
                **doc,
                task=command.task,
                observation=command.result,
                input_record=evaluated.input_record,
                context=evaluated.package,
                classification=TypeAdapter(Classification).validate_python(
                    observed.call.classification
                ),
                validation=validation_ref,
                decision=decision_ref,
                previous=previous,
                raw=measured,
                disposition=choice.disposition,
                assessments=assessment_refs,
                check_reason="blank_model_output",
                claim_presence=tuple(
                    AbsentClaim(claim=i.claim, assessment=i.assessment, present=False)
                    for i in indexed
                ),
                gaps=gaps,
                answer_form="blank_observation",
            )
        else:
            reasons = (
                choice.reason,
                *dict.fromkeys(
                    r
                    for _, a in evaluated.assessed
                    if a.outcome != "supported"
                    for r in a.check_reasons
                ),
            )
            row = Delivery(
                **doc,
                task=command.task,
                raw_answer=raw,
                delivered_answer=raw
                if choice.disposition == "released"
                else choice.edits.answer
                if choice.edits
                else None,
                disposition=choice.disposition,
                assessments=assessment_refs,
                reasons=tuple(r.code for r in reasons),
                observation=command.result,
                input_record=evaluated.input_record,
                context=evaluated.package,
                validation=validation_ref,
                decision=decision_ref,
                classification=TypeAdapter(Classification).validate_python(
                    observed.call.classification
                ),
                previous=previous,
                edits=choice.edits.edits if choice.edits else (),
                marking_format=MARKING if choice.edits else None,
                gaps=gaps,
                check_reasons=reasons,
                claim_presence=presence,
            )
        await data.append(row, key, frozenset(parents), tuple(indexed))
        await self._notice(
            unit, ctx, "validation.completed", validation_ref, choice.disposition, (deliver_ref,)
        )
        if choice.disposition in ("released", "qualified"):
            await self._notice(
                unit, ctx, "result.released", deliver_ref, choice.disposition, (validation_ref,)
            )
        return row

    async def _notice(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        name: str,
        subject: Ref,
        disposition: Disposition,
        joints: tuple[Ref, ...],
    ) -> None:
        now = self.policy.clock.now()
        await (await unit.outbox()).append(
            Event(
                id=self.policy.ids.new("evt"),
                revision=1,
                tenant=ctx.tenant,
                createdat=now,
                createdby=ctx.principal,
                source="urn:eaief:verification",
                subject=subject.id,
                time=now,
                type=f"eaief.{name}.v1",
                data=RevisionNotice(
                    kind="revision", record=subject, reason=disposition, evidence=joints
                ),
            )
        )
