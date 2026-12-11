"""Ask the configured, budgeted provider about an immutable citation and original claim span."""

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace

from pydantic import JsonValue, ValidationError

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    BudgetRefused,
    ConfigurationError,
    EAIEFError,
    InvalidValue,
    PolicyDenied,
)
from eaief.kernel.plugins import PluginManifest
from eaief.kernel.refs import Ref
from eaief.model import Claim, ClaimAssessment, ContextPackage, Evidence, JsonObject
from eaief.model.context_address import context_ref
from eaief.model.output import decode_json
from eaief.model.verification import CitationQuestion, CitationSegment, Outcome
from eaief.ports.context_call import CitationProvider
from eaief.services.budget import BudgetedCalls, CallBudget
from eaief.services.context import ContextService
from eaief.services.context.citation_call import CITATION_FORMAT, CitationVerdict

from .witnesses import Witness


@dataclass(frozen=True)
class EntailmentModel:
    context: ContextService
    calls: BudgetedCalls
    provider: CitationProvider
    adapter: Ref
    budget: Callable[[RequestContext, Ref, str], CallBudget]


def question_for(
    claim: Claim, package: ContextPackage, rows: Mapping[Ref, Witness]
) -> CitationQuestion | None:
    if claim.observation is None or claim.span is None or not claim.source_spans:
        return None
    segments = []
    for cited in claim.source_spans:
        w = rows.get(cited.evidence)
        if w is None or not w.captured:
            return None
        target = w.location + cited.pointer[len(w.pointer) :]
        matches = [
            CitationSegment(evidence=item.evidence, locator=item.locator)
            for item in package.items
            if item.evidence == cited.evidence
            and item.locator
            and (item.locator == target or item.locator.startswith(target + "/"))
        ]
        if not matches:
            return None
        segments.extend(matches)
    return CitationQuestion(
        observation=claim.observation, span=claim.span, segments=tuple(dict.fromkeys(segments))
    )


class EntailmentVerifier:
    def __init__(
        self,
        model: EntailmentModel | None = None,
        package: ContextPackage | None = None,
        witnesses: Mapping[Ref, Witness] | None = None,
    ):
        self.model = model
        self.package = package
        self.witnesses = witnesses or {}
        self.trace: JsonObject | None = None
        self.observation: Ref | None = None

    async def extract(
        self, context: RequestContext, answer: str, package: ContextPackage
    ) -> tuple[Claim, ...]:
        from .verifiers import declared_claims

        return declared_claims(context, answer, package, {"entailment"})

    async def assess(
        self, ctx: RequestContext, claim: Claim, evidence: tuple[Evidence, ...]
    ) -> ClaimAssessment:
        from .verifiers import contribution

        refs = tuple(Ref("evidence", e.id, e.revision, e.tenant) for e in evidence)
        model = self.model
        package = self.package
        facts: dict[str, JsonValue] = {
            "evidence": [asdict(ref) for ref in refs],
            "configured": model is not None and package is not None and bool(package.stage),
            "question": None,
            "response": None,
        }
        if not refs:
            self.trace = JsonObject(facts)
            return contribution(claim, (), "unsupported", "citation_unavailable")
        if model is None or package is None or not package.stage:
            self.trace = JsonObject(facts)
            return contribution(claim, (), "not_verifiable", "entailment_unconfigured")
        question = question_for(claim, package, self.witnesses)
        if question is None:
            self.trace = JsonObject(facts)
            return contribution(claim, (), "unsupported", "citation_unavailable")
        package_ref = context_ref(package)
        call_ctx = replace(
            ctx,
            request_id=digest(
                [
                    ctx.principal,
                    ctx.request_id,
                    asdict(model.adapter),
                    question.model_dump(mode="json"),
                ]
            ),
        )
        facts["question"] = question.model_dump(mode="json")
        facts["adapter"] = asdict(model.adapter)
        outcome: Outcome = "not_verifiable"
        code = "invalid_entailment_reply"
        try:
            budget = model.budget(call_ctx, package.task, package.stage)
            if budget.task != package.task or budget.stage != package.stage:
                raise ConfigurationError(
                    "The verification budget must belong to the stored task and stage."
                )
            chunk = await model.calls.complete_citation(
                call_ctx, budget, model.provider, model.adapter, package_ref, question
            )
            if chunk.observation is None or not chunk.final:
                raise InvalidValue("Missing terminal verdict.")
            async with model.context.inspector.for_assessment(
                call_ctx, package.task, chunk.observation
            ) as (_, source):
                fmt = source.model_input.render_format
                if (
                    source.model_input.context != package_ref
                    or fmt is None
                    or (fmt.name, fmt.version) != (CITATION_FORMAT.name, CITATION_FORMAT.version)
                    or fmt.settings is None
                    or fmt.settings.unpack() != question.model_dump(mode="json")
                    or not source.observation.call
                    or source.observation.call.state != "completed"
                    or source.observation.output != chunk.text
                ):
                    raise InvalidValue("The stored verdict does not describe the cited input.")
                self.observation = chunk.observation
                facts["observation"] = asdict(chunk.observation)
                facts["input_digest"] = source.model_input.input_digest
                facts["response"] = source.observation.output
                parsed = decode_json(chunk.text)
                verdict = CitationVerdict.model_validate(parsed)
            if verdict.verdict == "supports":
                outcome, code = "supported", "span_supports"
            elif verdict.verdict == "does not support":
                outcome, code = "unsupported", "span_does_not_support"
            else:
                code = "entailment_indeterminate"
        except BudgetRefused as refusal:
            facts["admission_problem"] = {
                "type": refusal.code,
                "level": refusal.level,
                "dimension": refusal.dimension,
            }
            code = "verification_budget_refused"
        except PolicyDenied as denial:
            facts["admission_problem"] = {"type": denial.code, "decision": denial.decision}
            code = "verification_egress_or_access_refused"
        except ValidationError:
            facts["problem"] = "invalid-verdict"
        except EAIEFError as error:
            facts["problem"] = error.code
        facts["result_code"] = code
        self.trace = JsonObject(facts)
        return contribution(claim, refs, outcome, code)


class _EntailmentFactory:
    manifest = PluginManifest(
        name="citation-entailment",
        version="1",
        port="ClaimVerifier",
        capabilities=("entailment",),
        configuration_schema={"type": "object", "additionalProperties": False},
    )

    def __call__(self, config: Mapping[str, JsonValue]) -> EntailmentVerifier:
        if config:
            raise ConfigurationError(
                "Bind a governed verification model in the service configuration."
            )
        return EntailmentVerifier()


citation_entailment = _EntailmentFactory()
