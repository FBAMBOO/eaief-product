"""Assess an exact stored context-backed model response under the caller's present authority."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import (
    CheckReason,
    Claim,
    ClaimAssessment,
    ContextPackage,
    JsonObject,
    Proposition,
    RecordFormat,
    Requirement,
    RequirementProfile,
    StrategyVersion,
)
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.model.verification import Outcome
from eaief.ports import SecurityUnit, transaction
from eaief.services.context import ContextService
from eaief.services.context.inspection import AssessmentInput
from eaief.services.requirements.evidence import field, has_conclusion
from eaief.services.requirements.store import reference

from .answers import DeclaredClaim
from .entailment import EntailmentModel
from .extraction import Extracted, extract
from .formats import Formats
from .verifiers import InstalledVerifier, claim_ref, combine, evaluate_plugins, reason
from .witnesses import Witness, conflicting, read_witnesses, same_subjects


@dataclass(frozen=True)
class FormatVersion:
    name: str
    version: str
    digest: str


@dataclass(frozen=True)
class ProfilePolicy:
    revision: StrategyVersion
    risk: str | None
    immaterial_optional: frozenset[Ref] = frozenset()


@dataclass(frozen=True)
class Evaluation:
    observation: Ref
    input_record: Ref
    package: Ref
    risk: str | None
    policy_revision: StrategyVersion | None
    complete: bool
    assessed: tuple[tuple[Claim, ClaimAssessment], ...]
    traces: dict[str, dict[str, JsonObject]] = dataclass_field(default_factory=dict)


@dataclass(frozen=True)
class AssessmentBasis:
    source: AssessmentInput
    profile: RequirementProfile | None
    requirements: tuple[Requirement, ...]
    formats: tuple[RecordFormat, ...]
    rows: dict[Ref, Witness]
    gaps: frozenset[Ref]


def _ordered(requirement: Requirement, formats: tuple[RecordFormat, ...]) -> bool:
    selector = requirement.selector
    return next(
        (
            fmt.ordered
            for fmt in formats
            if selector
            and (fmt.type_id, fmt.type_revision) == (selector.type_id, selector.type_revision)
        ),
        True,
    )


def _requirement(
    declared: DeclaredClaim,
    requirements: tuple[Requirement, ...],
    package: ContextPackage,
    formats: tuple[RecordFormat, ...],
) -> Requirement | None:
    spec = package.specification
    if spec is None:
        return None
    matches = []
    for requirement in requirements:
        selector = requirement.selector
        if selector is None or selector.predicate != declared.predicate:
            continue
        roles = tuple(field(spec, name) for name in selector.subject_fields)
        if not all(isinstance(s, str) for s in roles):
            continue
        if same_subjects(
            tuple(s for s in roles if isinstance(s, str)),
            declared.subjects,
            ordered=_ordered(requirement, formats),
        ):
            matches.append(requirement)
    return matches[0] if len(matches) == 1 else None


class Verification:
    """The public entry point accepts a task and an observation reference only."""

    def __init__(
        self,
        context: ContextService,
        formats: Sequence[FormatVersion],
        verifiers: Sequence[InstalledVerifier],
        policies: Mapping[tuple[Ref, str], ProfilePolicy] | None = None,
        *,
        entailment: EntailmentModel | None = None,
    ):
        self.context = context
        self.registry = Formats(context.policy)
        self.formats = tuple(formats)
        self.verifiers = tuple(verifiers)
        self.policies = dict(policies or {})
        self.entailment = entailment
        if len({v.identity.name for v in verifiers}) != len(verifiers):
            raise ConfigurationError("Each configured verifier requires a distinct name.")

    def _claim(
        self,
        ctx: RequestContext,
        observation: Ref,
        time: datetime,
        part: Extracted,
        requirement: Requirement | None,
        policy: ProfilePolicy | None,
    ) -> Claim:
        declared = part.declared
        requirement_ref = reference(requirement) if requirement else None
        material = not (
            requirement
            and requirement.priority == "optional"
            and policy
            and requirement_ref in policy.immaterial_optional
        )
        citations = (
            tuple(dict.fromkeys((*declared.citations, *declared.operands))) if declared else ()
        )
        return Claim(
            id=self.context.policy.ids.new("clm"),
            revision=1,
            tenant=ctx.tenant,
            created_at=time,
            created_by=ctx.principal,
            observation=observation,
            span=part.span,
            subjects=declared.subjects if declared else (),
            predicate=declared.predicate if declared else "unparsed",
            conclusion=canonical_json(declared.value).decode()
            if declared
            else "No verifiable proposition.",
            proposition=declared.proposition()
            if declared
            else Proposition(kind="opaque", value=None),
            citations=tuple(dict.fromkeys(c.evidence for c in citations)),
            source_spans=citations,
            cited_gap=declared.gap if declared else None,
            material=material,
            requirement=requirement_ref,
            epistemic_status=EpistemicStatus.ASSERTED if declared else EpistemicStatus.UNKNOWN,
            lifecycle_status=LifecycleStatus.RAW,
        )

    async def prepare(
        self, ctx: RequestContext, task: Ref, observation: Ref, *, withholds: bool = False
    ) -> Callable[[SecurityUnit], Awaitable[AssessmentBasis]]:
        resolve = await self.context.inspector.prepare_assessment(
            ctx, task, observation, withholds=withholds
        )

        async def collect(unit: SecurityUnit) -> AssessmentBasis:
            source = await resolve(unit)
            package = source.package
            formats = tuple(
                [await self.registry.read(unit, f.name, f.version, f.digest) for f in self.formats]
            )
            if len({(f.type_id, f.type_revision) for f in formats}) != len(formats):
                raise ConfigurationError("Choose one record format for each type revision.")
            profile: RequirementProfile | None = None
            requirements: tuple[Requirement, ...] = ()
            rows: dict[Ref, Witness] = {}
            gaps: set[Ref] = set()
            if package is not None:
                profile, requirements = await self.context.requirements.verification_profile(
                    unit, task, package.sufficiency_report
                )
                for item in package.open_gaps:
                    if await self.context.requirements.confirms_gap(unit, task, item):
                        gaps.add(item.gap)
                if package.as_of is not None and package.known_at is not None:
                    rows = await read_witnesses(
                        ctx,
                        unit,
                        self.context.requirements.catalogue,
                        package,
                        formats,
                        package.as_of,
                        package.known_at,
                    )
            return AssessmentBasis(source, profile, requirements, formats, rows, frozenset(gaps))

        return collect

    async def assess(self, ctx: RequestContext, task: Ref, observation: Ref) -> Evaluation:
        collect = await self.prepare(ctx, task, observation)
        async with transaction(self.context.policy.store, ctx, write=False) as unit:
            basis = await collect(unit)
        return await self._evaluate(ctx, observation, basis)

    async def _evaluate(
        self, ctx: RequestContext, observation: Ref, basis: AssessmentBasis
    ) -> Evaluation:
        # Model-backed verifiers must be free to acquire normal egress and budget
        # writers. The publisher later reconfirms this exact basis in its writer.
        source = basis.source
        package = source.package
        profile = basis.profile
        policy = self.policies.get((reference(profile), profile.task_type)) if profile else None
        if source.observation.output is None or source.observation.call is None:
            raise MissingRecord("The stored observation has no assessable output.")
        complete = source.observation.call.state == "completed"
        parts = await extract(ctx, source.observation.output, package, self.verifiers)
        assessed = []
        traces: dict[str, dict[str, JsonObject]] = {}
        for part in parts:
            requirement = (
                _requirement(part.declared, basis.requirements, package, basis.formats)
                if part.declared and package
                else None
            )
            claim = self._claim(
                ctx, observation, source.observation.created_at, part, requirement, policy
            )
            result = await self._assess_claim(
                ctx,
                basis.gaps,
                claim,
                requirement,
                package,
                basis.formats,
                basis.rows,
                part.reasons,
                complete,
                traces.setdefault(claim.id, {}),
            )
            assessed.append((claim, result))
        return Evaluation(
            observation,
            source.observation.input_record,
            source.view.reference,
            policy.risk if policy else None,
            policy.revision if policy else None,
            complete,
            tuple(assessed),
            traces,
        )

    async def _assess_claim(
        self,
        ctx: RequestContext,
        confirmed_gaps: frozenset[Ref],
        claim: Claim,
        requirement: Requirement | None,
        package: ContextPackage | None,
        formats: tuple[RecordFormat, ...],
        rows: dict[Ref, Witness],
        initial: tuple[CheckReason, ...],
        complete: bool,
        traces: dict[str, JsonObject],
    ) -> ClaimAssessment:
        reasons = list(initial)
        outcomes: list[Outcome] = []

        def fail(check: str, code: str, outcome: Outcome = "unsupported") -> None:
            reasons.append(reason(check, code))
            outcomes.append(outcome)

        comparison = claim.proposition
        kind = comparison.kind if comparison else "opaque"
        if not complete:
            fail("execution", "incomplete_model_output", "not_verifiable")
        if package is None or package.as_of is None or package.known_at is None:
            fail("execution", "package_unavailable", "not_verifiable")
        matching = tuple(w for w in rows.values() if w.identity(claim))
        eligible = tuple(
            w
            for w in matching
            if w.authority(requirement) and w.final and w.captured and has_conclusion(w.value)
        )
        selected = (
            tuple(rows[r] for r in claim.citations if r in rows)
            if claim.citations
            else (eligible or matching)
        )
        candidates = tuple(w for w in selected if w in eligible and w.cites_value(claim))
        identity = bool(selected) and all(w.identity(claim) for w in selected)
        authoritative = identity and all(w.authority(requirement) for w in selected)
        final = authoritative and all(w.final for w in selected)
        gap = None
        competing = conflicting(claim, eligible)
        if kind != "opaque" and package:
            if claim.citations and (
                len(selected) != len(claim.citations)
                or not all(w.cites_value(claim) for w in selected)
            ):
                fail("citation", "citation_unavailable")
            if claim.citations and selected and not identity:
                fail("identity", "subjects_or_predicate_mismatch")
            if selected and identity and not authoritative:
                fail("authority", "outside_authority")
            if authoritative and not final:
                fail("status", "not_final_in_force")
            if selected and not all(w.captured and has_conclusion(w.value) for w in selected):
                fail("support", "unavailable_conclusion")
            if kind == "abstention":
                if eligible:
                    competing = tuple(w.reference for w in eligible)
                if claim.cited_gap and requirement and not claim.citations:
                    for item in package.open_gaps:
                        if (
                            item.gap == claim.cited_gap
                            and item.requirement == claim.requirement
                            and same_subjects(
                                item.subjects,
                                claim.subjects,
                                ordered=_ordered(requirement, formats),
                            )
                            and item.gap in confirmed_gaps
                        ):
                            gap = item.gap
                            break
                if gap is None and not competing:
                    fail("support", "no_matching_package_gap")
                identity = authoritative = gap is not None
                final = False
            if competing:
                fail("conflict", "contrary_final", "contradicted")
        if kind == "abstention":
            fits = bool(gap or competing)
        elif selected:
            fits = any(w.fits for w in selected)
        else:
            selector = requirement.selector if requirement else None
            fits = bool(
                selector
                and any(
                    (f.type_id, f.type_revision) == (selector.type_id, selector.type_revision)
                    for f in formats
                )
            )
        verifiers = await evaluate_plugins(
            ctx,
            claim,
            self.verifiers,
            candidates,
            fits,
            package=package,
            model=self.entailment,
            traces=traces,
        )
        votes = [v.outcome for v in verifiers if v.outcome is not None]
        if not votes:
            fail("execution", "no_applicable_verifier", "not_verifiable")
        specific = any(v == "supported" for v in votes)
        if specific and not ((identity and authoritative and final and candidates) or gap):
            fail("support", "unwitnessed_verifier_positive")
        outcome = combine([*outcomes, *votes])
        reasons.extend(r for v in verifiers if v.applies for r in v.reasons)
        return ClaimAssessment(
            id=self.context.policy.ids.new("asm"),
            revision=1,
            tenant=ctx.tenant,
            created_at=claim.created_at,
            created_by=ctx.principal,
            claim=claim_ref(claim),
            witnesses=tuple(w.reference for w in candidates) if gap is None else (),
            gap_witness=gap,
            identity_matches=identity,
            authoritative=authoritative,
            final_in_force=final,
            conclusion_supported=specific,
            competing_evidence=competing,
            outcome=outcome,
            as_of=package.as_of if package else None,
            known_at=package.known_at if package else None,
            check_reasons=tuple(reasons),
            verifiers=verifiers,
        )
