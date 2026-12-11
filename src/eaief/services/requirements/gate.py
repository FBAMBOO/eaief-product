"""Evaluate a task and publish its sufficiency report with its complete gap register."""

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Literal, TypedDict

from eaief.kernel.canonical import digest
from eaief.kernel.clock import as_utc
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    SnapshotConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    EvaluateGate,
    Gap,
    GatePublication,
    JsonObject,
    ReportGap,
    Requirement,
    RequirementProfile,
    SufficiencyReport,
    TaskSpecification,
)
from eaief.model.context import ContextCondition, ContextGap
from eaief.model.information import LifecycleStatus
from eaief.model.tasks import RequirementAssessment, UnevaluatedReason
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import ENTITY_CANDIDATES, catalogue_data
from eaief.services.catalog import Catalogue
from eaief.services.catalog.witnesses import audience, observation
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import authority
from eaief.services.retrieval import GovernedIndex
from eaief.services.retrieval.plans import Retrieval

from .evidence import EvidenceSearch, Match, Reason, field
from .intake import Specifications, require_task, specification
from .profiles import Profiles, derivation_key, select_profile
from .proposals import ProposalModel
from .publication import publish_gate
from .store import Writes, notice, reference

Decision = Literal[
    "not_evaluated", "awaiting_input", "not_applicable", "blocked", "conditional", "ready"
]


class ProfileField(TypedDict, total=False):
    profile: Ref


def applicability(requirement: Requirement, spec: TaskSpecification) -> bool | None:
    predicate = requirement.predicate
    if predicate is None:
        return True
    value = field(spec, predicate.field)
    if value is None:
        return None
    if predicate.operator == "contains":
        if isinstance(value, str) and isinstance(predicate.operand, str):
            return predicate.operand in value
        if isinstance(value, list):
            return any(type(v) is type(predicate.operand) and v == predicate.operand for v in value)
        return None
    equal = type(value) is type(predicate.operand) and value == predicate.operand
    return equal if predicate.operator == "eq" else not equal


def decide(
    profile: RequirementProfile | None,
    assessments: Sequence[RequirementAssessment],
    awaited: Sequence[str],
    conditions: Sequence[str],
) -> Decision:
    if profile is None or not profile.requirements:
        return "not_evaluated"
    if profile.lifecycle_status == LifecycleStatus.CANDIDATE or awaited:
        return "awaiting_input"
    hard = [a for a in assessments if a.hard and a.state != "inapplicable"]
    if not hard:
        return "not_applicable"
    if any(a.state == "gap" for a in hard):
        return "blocked"
    if conditions:
        return "conditional"
    return "ready"


class Requirements:
    """Checkpoint operations for task intake, profile review and a stage's gate."""

    def __init__(
        self,
        policy: Enforcement,
        catalogue: Catalogue,
        *,
        model: ProposalModel | None = None,
        derive_profiles: bool = False,
    ) -> None:
        self.policy = policy
        self.catalogue = catalogue
        self.writes = Writes(policy)
        self.specifications = Specifications(self.writes, model)
        self.profiles = Profiles(self.writes, model, derive_profiles)

    async def verification_profile(
        self, unit: SecurityUnit, task: Ref, report: Ref | None
    ) -> tuple[RequirementProfile | None, tuple[Requirement, ...]]:
        """Resolve the reviewed profile pinned by this task's stored gate publication."""
        if report is None:
            return None, ()
        stored = await (await unit.repository(SufficiencyReport)).get(report)
        if stored.task != task:
            raise MissingRecord("The report does not belong to this task.")
        if stored.profile is None:
            return None, ()
        profile = await (await unit.repository(RequirementProfile)).get(stored.profile)
        repo = await unit.repository(Requirement)
        return profile, tuple([await repo.get(ref) for ref in profile.requirements])

    async def confirms_gap(self, unit: SecurityUnit, task: Ref, entry: ContextGap) -> bool:
        """Verify the package's exact gap revision in the assessment transaction."""
        try:
            stored = await (await unit.repository(Gap)).get(entry.gap)
        except MissingRecord:
            return False
        return (
            stored.task == task
            and stored.requirement == entry.requirement
            and stored.reason == entry.reason
        )

    async def _gap(
        self, unit: SecurityUnit, ctx: RequestContext, task: Ref, requirement: Ref, reason: Reason
    ) -> Gap:
        key = digest([ctx.principal, asdict(task), asdict(requirement), reason])
        state = await unit.security()
        repo = await unit.repository(Gap)
        prior = await state.get("requirement-gap", key)
        if prior is not None:
            return await repo.get(Ref("gap", str(prior.unpack()["id"]), 1, ctx.tenant))
        row = Gap(
            id=self.policy.ids.new("gap"),
            revision=1,
            tenant=ctx.tenant,
            created_at=self.policy.clock.now(),
            created_by=ctx.principal,
            task=task,
            requirement=requirement,
            reason=reason,
            detail=f"The requirement has a {reason} evidence gap.",
        )
        await repo.append(row, 0)
        await state.put("requirement-gap", key, JsonObject({"id": row.id}))
        await notice(unit, self.policy, ctx, row, "gap.changed", reason)
        return row

    async def _report(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        at: datetime,
        known: datetime,
        retrieved: Mapping[Ref, tuple[Ref, ...]],
    ) -> SufficiencyReport:
        spec = await specification(unit, task)
        profile = await select_profile(unit, spec.task_type)
        state = await unit.security()
        now = self.policy.clock.now()
        if known > now:
            raise InvalidValue("Knowledge time cannot be later than the injected clock.")
        search = EvidenceSearch(
            unit, self.catalogue, ctx, await audience(unit, ctx), task, at, known, now
        )
        assessments = []
        gaps = []
        details: list[ContextCondition] = []
        conditions: list[str] = []
        awaited = []
        witnesses: list[Ref] = []
        reason: UnevaluatedReason | None = None
        if profile is None:
            stored = await state.get("profile-derivation", derivation_key(ctx, task, spec))
            reason = "derivation_unavailable" if self.profiles.derive_enabled else "derivation_off"
            if (
                self.profiles.derive_enabled
                and stored
                and stored.unpack().get("reason") == "derivation_denied"
            ):
                reason = "derivation_denied"
        elif not profile.requirements:
            reason = "empty_profile"
        else:
            if profile.lifecycle_status == LifecycleStatus.CANDIDATE:
                awaited.append(f"Review profile {profile.id} revision {profile.revision}.")
            required = await unit.repository(Requirement)
            members = [(ref, await required.get(ref)) for ref in profile.requirements]
            mapped: dict[Ref, Match] = {}
            resolved: dict[str, str | None] = {}
            if any(r.selector and r.selector.entity_mapping for _, r in members):
                mark = await state.get("catalogue-index", ENTITY_CANDIDATES)
                if mark is None or mark.unpack().get("complete") is not True:
                    raise ConfigurationError(
                        "Complete the catalogue entity candidate catch-up before evaluation."
                    )
                for ref, r in members:
                    selector = r.selector
                    if (
                        selector is None
                        or not selector.entity_mapping
                        or len(selector.subject_fields) != 1
                        or r.priority == "optional"
                        or applicability(r, spec) is not True
                    ):
                        continue
                    match = await search.match(spec, r, retrieved.get(ref, ()))
                    mapped[ref] = match
                    key = selector.subject_fields[0]
                    # A dependent requirement can use only one consistently resolved hard mapping.
                    resolved[key] = (
                        match.entity
                        if key not in resolved or resolved[key] == match.entity
                        else None
                    )
            for ref, r in members:
                applies = applicability(r, spec)
                hard = r.priority != "optional" and applies is not False
                if applies is False:
                    assessments.append(
                        RequirementAssessment(requirement=ref, state="inapplicable", hard=False)
                    )
                    continue
                if hard and applies is None and r.predicate:
                    awaited.append(f"Clarify field {r.predicate.field}.")
                if hard and r.selector and r.selector.entity_mapping:
                    awaited.extend(
                        f"Clarify field {a.field}."
                        for a in spec.ambiguities
                        if a.field in r.selector.subject_fields
                    )
                if applies is None:
                    match = Match("unknown")
                elif ref in mapped:
                    match = mapped[ref]
                else:
                    match = await search.match(
                        spec,
                        r,
                        retrieved.get(ref, ()),
                        None if r.selector and r.selector.entity_mapping else resolved,
                    )
                subject_keys = r.selector.subject_fields if r.selector else ()
                subjects = tuple(
                    val
                    for key in subject_keys
                    if isinstance(
                        val := (
                            resolved.get(key, field(spec, key))
                            if r.selector and not r.selector.entity_mapping
                            else field(spec, key)
                        ),
                        str,
                    )
                )
                if match.reason is None:
                    assessments.append(
                        RequirementAssessment(
                            requirement=ref,
                            state="satisfied",
                            hard=hard,
                            evidence=match.evidence,
                            conclusions=match.conclusions,
                            subjects=subjects,
                        )
                    )
                    witnesses.extend(match.evidence)
                else:
                    gap = await self._gap(unit, ctx, task, ref, match.reason)
                    gaps.append(reference(gap))
                    assessments.append(
                        RequirementAssessment(
                            requirement=ref,
                            state="gap",
                            hard=hard,
                            gap=reference(gap),
                            subjects=subjects,
                            conflict_sides=match.evidence if match.reason == "conflicting" else (),
                        )
                    )
                    if not hard:
                        conditions.append(
                            f"Requirement {ref.id} revision {ref.revision}: {r.description}"
                        )
                        details.append(ContextCondition(requirement=ref, text=conditions[-1]))
        decision = decide(profile, assessments, awaited, conditions)
        profile_field: ProfileField = {"profile": reference(profile)} if profile is not None else {}
        report = SufficiencyReport(
            id=self.policy.ids.new("suf"),
            revision=1,
            tenant=ctx.tenant,
            created_at=now,
            created_by=ctx.principal,
            task=task,
            **profile_field,
            decision=decision,
            stage=stage,
            gaps=tuple(gaps),
            evidence=tuple(dict.fromkeys(witnesses)),
            conditions=tuple(conditions),
            assessments=tuple(assessments),
            awaited_input=tuple(dict.fromkeys(awaited)),
            unevaluated_reason=reason,
        )
        key = digest(
            [
                ctx.principal,
                asdict(reference(spec)),
                report.digest,
                at.isoformat(),
                known.isoformat(),
                now.isoformat(),
            ]
        )
        repo = await unit.repository(SufficiencyReport)
        cached = await state.get("gate-report", key)
        if cached is not None:
            return await repo.get(Ref("gate", str(cached.unpack()["id"]), 1, ctx.tenant))
        await repo.append(report, 0)
        await state.put("gate-report", key, JsonObject({"id": report.id}))
        await publish_gate(
            unit,
            task,
            stage,
            GatePublication(
                report=reference(report),
                specification=reference(spec),
                as_of=at,
                known_at=known,
                condition_details=tuple(details),
            ),
        )
        await notice(unit, self.policy, ctx, report, "gate.evaluated", decision)
        return report

    async def _passage_access(
        self, ctx: RequestContext, task: Ref, requested: Mapping[Ref, tuple[Ref, ...]], at: datetime
    ) -> tuple[dict[Ref, tuple[Ref, ...]], tuple[str | None, str | None] | None]:
        """Redeem recorded citations under current authority before opening the gate writer."""
        refs = dict.fromkeys(hit for hits in requested.values() for hit in hits)
        if not refs:
            return {}, None
        async with self.writes.authorised(ctx, "gate.evaluate", task, write=False) as (unit, _):
            stamp = (await authority(unit, ctx)).stamp
        allowed = set()
        retrieval = Retrieval(GovernedIndex(self.policy), sources=self.catalogue.sources)
        for ref in refs:
            if (
                ref.tenant != ctx.tenant
                or ref.kind != "other_registered"
                or not ref.id.startswith("rtr_")
            ):
                continue
            try:
                decision = await self.policy.enforce(
                    ctx, "retrieval.query", ref, supported=frozenset({"verify_acl"})
                )
                if decision.obligations:
                    await retrieval.read_result(ctx, ref, as_of=at)
            except (MissingRecord, PolicyDenied):
                continue
            allowed.add(ref)
        return {
            key: tuple(h for h in hits if h in allowed) for key, hits in requested.items()
        }, stamp

    async def evaluate(
        self,
        ctx: RequestContext,
        command: EvaluateGate,
        *,
        as_of: datetime | None = None,
        known_at: datetime | None = None,
        retrieved: Mapping[Ref, tuple[Ref, ...]] | None = None,
    ) -> SufficiencyReport:
        require_task(ctx, command.task)
        if command.tenant != ctx.tenant or command.created_by != ctx.principal:
            raise InvalidValue("Supply a local author-bound gate command.")
        evidence = dict(retrieved or {})

        def iso(t: datetime | None) -> str | None:
            return as_utc(t).isoformat() if t is not None else None

        fingerprint = digest(
            [
                asdict(command.task),
                command.stage,
                iso(as_of),
                iso(known_at),
                [
                    [asdict(ref), [asdict(h) for h in hits]]
                    for ref, hits in sorted(
                        evidence.items(), key=lambda item: (item[0].id, item[0].revision)
                    )
                ],
            ]
        )

        permitted, stamp = await self._passage_access(
            ctx, command.task, evidence, as_utc(as_of or self.policy.clock.now())
        )

        async def check_access(unit: SecurityUnit) -> None:
            if stamp is not None and (await authority(unit, ctx)).stamp != stamp:
                raise SnapshotConflict("Passage authority changed before gate publication.")

        async def apply(unit: SecurityUnit) -> SufficiencyReport:
            await check_access(unit)
            now = self.policy.clock.now()
            return await self._report(
                unit,
                ctx,
                command.task,
                command.stage,
                as_utc(as_of or now),
                as_utc(known_at or now),
                permitted,
            )

        async def replay(unit: SecurityUnit, report: SufficiencyReport) -> None:
            await check_access(unit)
            for assessment in report.assessments:
                key = assessment.requirement
                if assessment.evidence and permitted.get(key, ()) != evidence.get(key, ()):
                    raise MissingRecord("The report is unavailable.")
            view = await audience(unit, ctx)
            data = await catalogue_data(unit)
            disclosed = (w for a in report.assessments for w in a.conflict_sides)
            for witness in dict.fromkeys((*report.evidence, *disclosed)):
                row = await observation(unit, view, await data.witness_hit(witness.id))
                if not row.readable or row.withheld:
                    raise MissingRecord("The report is unavailable.")

        return await self.writes.run(
            ctx, "gate.evaluate", command.task, fingerprint, SufficiencyReport, apply, replay
        )

    async def verification_gaps(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        task: Ref,
        matched: tuple[Ref, ...],
        *,
        unassigned: bool,
        supported: frozenset[Ref],
        report: Ref | None,
    ) -> tuple[Ref, ...]:
        """Open evidence gaps on the requirements the stored answer did not resolve."""
        _, members = await self.verification_profile(unit, task, report)
        bound = {reference(r): r for r in members}
        refs = set(matched)
        if not refs <= bound.keys():
            raise MissingRecord("The verification requirement does not belong to this task.")
        if unassigned:
            # A wholly unassessable answer supplies no finding for the requirements
            # it was asked to address. Retain the actual profile's requirement references.
            refs.update(bound.keys() - supported)
        return tuple(
            [
                reference(await self._gap(unit, ctx, task, ref, "unverified"))
                for ref in sorted(refs, key=lambda r: (r.id, r.revision))
            ]
        )

    async def report_gap(self, ctx: RequestContext, command: ReportGap, report: Ref) -> Gap:
        require_task(ctx, command.task)
        if command.tenant != ctx.tenant or command.created_by != ctx.principal:
            raise InvalidValue("Supply a local author-bound gap command.")

        async def existing(unit: SecurityUnit) -> Gap:
            evaluated = await (await unit.repository(SufficiencyReport)).get(report)
            if evaluated.task == command.task and evaluated.created_by == ctx.principal:
                for item in evaluated.assessments:
                    if item.requirement == command.requirement and item.gap:
                        return await (await unit.repository(Gap)).get(item.gap)
            raise MissingRecord("The evaluated gap is unavailable.")

        return await self.writes.run(
            ctx,
            "gap.report",
            command.task,
            digest([command.model_dump(mode="json"), asdict(report)]),
            Gap,
            existing,
        )
