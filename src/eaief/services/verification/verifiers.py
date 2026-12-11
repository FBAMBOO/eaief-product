"""Trusted plugin registration, specific-conclusion checks and deterministic result combination."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import isfinite

import anyio
from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import SystemClock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.ids import IdGenerator
from eaief.kernel.plugins import PluginManifest, discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import (
    CheckReason,
    Claim,
    ClaimAssessment,
    ContextPackage,
    Evidence,
    JsonObject,
    StrategyVersion,
    VerifierResult,
)
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.model.verification import Outcome
from eaief.ports.adapters import ClaimVerifier
from eaief.services.requirements.evidence import has_conclusion

from .answers import parse_answer
from .entailment import EntailmentModel, EntailmentVerifier
from .numeric import NumericVerifier
from .witnesses import Witness


def reason(check: str, code: str) -> CheckReason:
    return CheckReason.model_validate_json(canonical_json({"check": check, "code": code}))


def claim_ref(claim: Claim) -> Ref:
    return Ref("other_registered", claim.id, claim.revision, claim.tenant)


def declared_claims(
    ctx: RequestContext, answer: str, package: ContextPackage, kinds: set[str]
) -> tuple[Claim, ...]:
    ids = IdGenerator(SystemClock())
    parsed = parse_answer(answer)
    result = []
    for part in parsed.parts:
        declared = part.declaration
        if declared is None or declared.kind not in kinds:
            continue
        result.append(
            Claim(
                id=ids.new("clm"),
                revision=1,
                tenant=ctx.tenant,
                created_by=ctx.principal,
                created_at=package.created_at,
                subjects=declared.subjects,
                predicate=declared.predicate,
                conclusion=canonical_json(declared.value).decode(),
                material=True,
                citations=tuple(dict.fromkeys(c.evidence for c in declared.citations)),
                span=part.span,
                proposition=declared.proposition(),
                cited_gap=declared.gap,
                source_spans=declared.citations,
                epistemic_status=EpistemicStatus.ASSERTED,
                lifecycle_status=LifecycleStatus.RAW,
            )
        )
    return tuple(result)


def contribution(
    claim: Claim, refs: tuple[Ref, ...], outcome: Outcome, code: str, gap: Ref | None = None
) -> ClaimAssessment:
    return ClaimAssessment(
        id=claim.id.replace("clm_", "asm_", 1),
        tenant=claim.tenant,
        revision=1,
        created_at=claim.created_at,
        created_by=claim.created_by,
        claim=claim_ref(claim),
        witnesses=refs,
        identity_matches=True,
        authoritative=True,
        final_in_force=bool(refs),
        conclusion_supported=outcome == "supported",
        competing_evidence=(),
        outcome=outcome,
        gap_witness=gap,
        check_reasons=(reason("support", code),),
    )


class StructuredRecordVerifier:
    """Compare a typed conclusion with the values selected by the registered record format."""

    def __init__(self, values: Mapping[Ref, JsonValue] | None = None):
        self.values = values

    async def extract(
        self, context: RequestContext, answer: str, package: ContextPackage
    ) -> tuple[Claim, ...]:
        return declared_claims(context, answer, package, {"record", "abstention"})

    async def assess(
        self, context: RequestContext, claim: Claim, evidence: tuple[Evidence, ...]
    ) -> ClaimAssessment:
        refs = tuple(Ref("evidence", e.id, e.revision, e.tenant) for e in evidence)
        values = (
            [self.values[ref] for ref in refs]
            if self.values is not None
            else [json.loads(e.conclusion) for e in evidence]
        )
        proposition = claim.proposition
        outcome: Outcome = "not_verifiable"
        gap = None
        if proposition is not None and proposition.kind == "abstention":
            if evidence:
                outcome = "contradicted"
            elif claim.cited_gap:
                gap = claim.cited_gap
                outcome = "supported"
        elif proposition is not None and proposition.kind == "record":
            comparable = [v for v in values if has_conclusion(v)]
            if comparable:
                outcome = (
                    "supported"
                    if all(
                        canonical_json(v) == canonical_json(proposition.value) for v in comparable
                    )
                    else "contradicted"
                )
            else:
                outcome = "unsupported"
        return contribution(claim, refs, outcome, outcome, gap)


class _StructuredFactory:
    manifest = PluginManifest(
        name="structured-record",
        version="1",
        port="ClaimVerifier",
        capabilities=("record", "abstention"),
        configuration_schema={"type": "object", "additionalProperties": False},
    )

    def __call__(self, config: Mapping[str, JsonValue]) -> StructuredRecordVerifier:
        if config:
            raise ConfigurationError(
                "The structured verifier takes its formats from the governed registry."
            )
        return StructuredRecordVerifier()


structured_record = _StructuredFactory()


@dataclass(frozen=True)
class InstalledVerifier:
    identity: StrategyVersion
    plugin: ClaimVerifier
    kinds: frozenset[str]
    needs_format: bool
    timeout: float

    def __post_init__(self) -> None:
        if not isfinite(self.timeout) or self.timeout <= 0:
            raise ConfigurationError("Choose a finite, positive verifier timeout.")

    @classmethod
    def load(
        cls, identity: StrategyVersion, kinds: frozenset[str], *, needs_format: bool, timeout: float
    ) -> "InstalledVerifier":
        plugin = discover_plugins("eaief.verifiers").get(identity.name)
        if (
            not plugin
            or plugin.manifest.version != identity.version
            or not kinds <= set(plugin.manifest.capabilities)
        ):
            raise ConfigurationError("Install the configured verifier and version.")
        obj = plugin.factory(identity.settings.unpack() if identity.settings else {})
        if not callable(getattr(obj, "extract", None)) or not callable(
            getattr(obj, "assess", None)
        ):
            raise ConfigurationError("The verifier does not implement ClaimVerifier.")
        from typing import cast

        return cls(identity, cast(ClaimVerifier, obj), kinds, needs_format, timeout)


async def evaluate_plugins(
    ctx: RequestContext,
    claim: Claim,
    plugins: Sequence[InstalledVerifier],
    witnesses: tuple[Witness, ...],
    format_matches: bool,
    *,
    package: ContextPackage | None = None,
    model: EntailmentModel | None = None,
    traces: dict[str, JsonObject] | None = None,
) -> tuple[VerifierResult, ...]:
    kind = claim.proposition.kind if claim.proposition else "opaque"
    # Decide all applicability before calling even the first plugin.
    plan = [
        (v, kind != "opaque" and kind in v.kinds and (not v.needs_format or format_matches))
        for v in plugins
    ]
    results = []
    for configured, applies in plan:
        if not applies:
            results.append(
                VerifierResult(
                    verifier=configured.identity,
                    applies=False,
                    outcome=None,
                    reasons=(reason("execution", "inapplicable"),),
                )
            )
            continue
        relevant = tuple(w for w in witnesses if not configured.needs_format or w.fits)
        evidence = tuple(w.evidence for w in relevant)
        plugin = configured.plugin
        if type(plugin) is NumericVerifier:
            plugin = NumericVerifier({w.reference: w for w in relevant})
        elif type(plugin) is EntailmentVerifier:
            plugin = EntailmentVerifier(model, package, {w.reference: w for w in relevant})
        elif type(plugin) is StructuredRecordVerifier:
            plugin = StructuredRecordVerifier({w.reference: w.value for w in relevant})
        try:
            with anyio.fail_after(configured.timeout):
                # Do not share a mutable JSON subtree with a plugin or a subsequent verifier.
                proposal = await plugin.assess(
                    ctx, Claim.model_validate_json(claim.model_dump_json()), evidence
                )
            if not isinstance(proposal, ClaimAssessment):
                raise InvalidValue("Invalid verifier assessment.")
            proposal = ClaimAssessment.model_validate_json(proposal.model_dump_json())
            allowed = {w.reference for w in relevant}
            if (
                proposal.claim != claim_ref(claim)
                or proposal.tenant != ctx.tenant
                or not set(proposal.witnesses) <= allowed
                or not set(proposal.competing_evidence) <= allowed
                or (proposal.gap_witness is not None and proposal.gap_witness != claim.cited_gap)
            ):
                raise InvalidValue("Unbound verifier assessment.")
            outcome = proposal.outcome
            reasons = proposal.check_reasons
            if traces is not None and isinstance(plugin, StructuredRecordVerifier):
                traces[configured.identity.name] = JsonObject(
                    {"values": [w.value for w in relevant]}
                )
            if (
                traces is not None
                and isinstance(plugin, (NumericVerifier, EntailmentVerifier))
                and plugin.trace is not None
            ):
                traces[configured.identity.name] = plugin.trace
        except Exception as error:
            outcome = "not_verifiable"
            # Failure provenance is typed and does not expose exception text or private inputs.
            code = "verifier_timeout" if isinstance(error, TimeoutError) else "verifier_failure"
            reasons = (reason("execution", code),)
            if traces is not None:
                traces[configured.identity.name] = JsonObject(
                    {
                        "exception": "timeout"
                        if isinstance(error, TimeoutError)
                        else "invalid_or_failed"
                    }
                )
        results.append(
            VerifierResult(
                verifier=configured.identity, applies=True, outcome=outcome, reasons=reasons
            )
        )
    return tuple(results)


def combine(outcomes: Sequence[Outcome]) -> Outcome:
    for outcome in ("contradicted", "unsupported", "not_verifiable"):
        if outcome in outcomes:
            return outcome
    return "supported" if outcomes else "not_verifiable"
