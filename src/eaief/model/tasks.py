"""Task intake, requirements, retrieval plans and immutable model inputs."""

from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from eaief.kernel.context import ControlMode
from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref

from .base import Count, Digest, Instant, JsonObject, Positive, Revision, Score, Text, Value
from .budget import BudgetSpend
from .context import (
    ContextBudget,
    ContextCondition,
    ContextConflict,
    ContextGap,
    ContextOmission,
    GateDecision,
    Standing,
    StrategyVersion,
)
from .information import AuthorityScope, Classification, LifecycleStatus
from .references import (
    AdapterRef,
    BudgetRef,
    CommandRef,
    ContextRef,
    DeliveryRef,
    EvidenceRef,
    GapRef,
    GateRef,
    InformationRef,
    KnowledgeRef,
    ModeDecisionRef,
    PolicyRef,
    ProfileRef,
    PromptRef,
    RequestRef,
    RequirementRef,
    RetrievalPlanRef,
    ReviewDecisionRef,
    SourceRef,
    SpecificationRef,
    TaskRef,
    WorkflowRunRef,
)
from .state_machines import TaskState


class OriginalPrompt(Revision):
    """Preserve the prompt as received, including its original whitespace."""

    prefix = "prm"
    text: Text


class RequestEnvelope(Revision):
    """Bind a prompt to the principal, purpose and requested control mode."""

    prefix = "req"
    prompt: PromptRef
    principal: Text
    purpose: Text
    control_mode: ControlMode
    trace_id: Text


class Ambiguity(Value):
    """Identify an unresolved field and the clarification it needs."""

    field: Text
    question: Text


class EvidenceSelector(Value):
    """Match a registered payload revision and exact claim or passage metadata."""

    channel: Literal["catalogue", "retrieval"]
    type_id: Text
    type_revision: Positive
    subject_fields: tuple[Text, ...] = Field(min_length=1)
    predicate: Text
    entity_mapping: bool = Field(default=False, exclude_if=lambda v: not v)
    conclusion_field: Text | None = None
    record_status: Literal["draft", "final"] | None = None

    @model_validator(mode="after")
    def _mapping_status(self) -> Self:
        if self.entity_mapping and self.record_status == "draft":
            raise InvalidValue("An entity mapping cannot use a draft record.")
        return self


class TaskSpecification(Revision):
    """Define the task objective, subjects, constraints and acceptance criteria."""

    prefix = "spc"
    task_type: Text
    objective: Text
    subjects: tuple[Text, ...]
    constraints: tuple[Text, ...]
    criteria: tuple[Text, ...]
    ambiguities: tuple[Ambiguity, ...] = Field(default=(), exclude_if=lambda v: not v)
    fields: JsonObject | None = Field(default=None, exclude_if=lambda v: v is None)


TaskOutcome = Literal[
    "released",
    "conditional",
    "qualified",
    "withheld",
    "released_by_review",
    "withheld_by_review",
    "review_expired",
    "ungated",
]


class Task(Revision):
    """Track an intake envelope and specification through the task state machine."""

    prefix = "tsk"
    request: RequestRef
    specification: SpecificationRef
    state: TaskState
    run: WorkflowRunRef | None = Field(default=None, exclude_if=lambda v: v is None)
    effective_mode: ControlMode | None = Field(default=None, exclude_if=lambda v: v is None)
    mode_decision: ModeDecisionRef | None = Field(default=None, exclude_if=lambda v: v is None)
    delivery: DeliveryRef | None = Field(default=None, exclude_if=lambda v: v is None)
    review: ReviewDecisionRef | None = Field(default=None, exclude_if=lambda v: v is None)
    outcome: TaskOutcome | None = Field(default=None, exclude_if=lambda v: v is None)
    transition_reason: (
        Literal["cancellation", "deadline", "retry_exhausted", "stage_failure", "unassessed"] | None
    ) = Field(default=None, exclude_if=lambda v: v is None)


class Operation(Revision):
    """Track the asynchronous outcome of a command."""

    prefix = "opr"
    command: CommandRef
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    result: Ref | None = None
    problem_code: Text | None = None
    task: TaskRef | None = Field(default=None, exclude_if=lambda v: v is None)
    run: WorkflowRunRef | None = Field(default=None, exclude_if=lambda v: v is None)


class EvidenceRule(Value):
    """Authority, age, review standing and corroboration required of evidence."""

    authority: AuthorityScope
    max_age_seconds: Count | None = None
    minimum_status: LifecycleStatus
    independent_sources: Positive


class Predicate(Value):
    """Compare a task specification field with a literal operand."""

    field: Text
    operator: Literal["eq", "ne", "contains"]
    operand: str | int | bool


def validate_requirement_predicate(
    priority: Literal["required", "conditional", "optional"], predicate: Predicate | None
) -> None:
    if priority == "conditional" and predicate is None:
        raise InvalidValue("A conditional requirement needs an applicability predicate.")
    if priority == "required" and predicate is not None:
        raise InvalidValue("A required requirement applies unconditionally.")


class Requirement(Revision):
    """Describe one evidence need. A conditional requirement needs a predicate."""

    prefix = "rqt"
    description: Text
    priority: Literal["required", "conditional", "optional"]
    predicate: Predicate | None = None
    evidence_rule: EvidenceRule
    selector: EvidenceSelector | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _conditional(self) -> Self:
        validate_requirement_predicate(self.priority, self.predicate)
        return self


class KnowledgeSelector(Value):
    """Name one publication slot. It selects; policy decides each use."""

    scope: Text
    series: Text


class RequirementProfile(Revision):
    """Version the requirements associated with a task type."""

    prefix = "prf"
    task_type: Text
    requirements: tuple[RequirementRef, ...]
    lifecycle_status: LifecycleStatus
    knowledge: tuple[KnowledgeSelector, ...] = Field(default=(), exclude_if=lambda v: not v)


KnowledgeRefusal = Literal[
    "policy-denied",
    "not-active",
    "not-in-force",
    "dependency-stopped",
    "dependency-cycle",
    "chain-too-deep",
    "chain-over-bound",
    "class-not-configured",
    "notice-outstanding",
    "support-lost",
    "evidence-unavailable",
    "record-unavailable",
]


class SelectedKnowledge(Value):
    """What one selector contributed to a projection. It carries no text of the item."""

    selector: KnowledgeSelector
    outcome: Literal["used", "empty", "refused"]
    item: KnowledgeRef | None = Field(default=None, exclude_if=lambda v: v is None)
    reason: KnowledgeRefusal | None = Field(default=None, exclude_if=lambda v: v is None)
    decision: PolicyRef | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _outcome(self) -> Self:
        if (
            (self.outcome == "used") != (self.item is not None)
            or (self.outcome == "refused") != (self.reason is not None)
            or (self.decision is not None and self.reason != "policy-denied")
        ):
            raise ValueError("A selection names its item or its refusal, never both.")
        return self


class KnowledgeSelection(Revision):
    """Record each selector's outcome for one projection. No rows means no selectors applied."""

    prefix = "kns"
    task: TaskRef
    stage: Text
    profile: ProfileRef | None = Field(default=None, exclude_if=lambda v: v is None)
    rows: tuple[SelectedKnowledge, ...] = ()
    context: ContextRef | None = Field(default=None, exclude_if=lambda v: v is None)
    previous: Ref | None = Field(default=None, exclude_if=lambda v: v is None)


class Gap(Revision):
    """Explain a task's unmet requirement."""

    prefix = "gap"
    task: TaskRef
    requirement: RequirementRef
    reason: Literal["missing", "unknown", "expired", "conflicting", "inaccessible", "unverified"]
    detail: Text


class RequirementAssessment(Value):
    """Bind the requirement revision and its applicability to its witnesses or gap."""

    requirement: RequirementRef
    state: Literal["satisfied", "gap", "inapplicable"]
    hard: bool
    gap: GapRef | None = None
    evidence: tuple[EvidenceRef, ...] = ()

    subjects: tuple[Text, ...] = Field(default=(), exclude_if=lambda v: not v)
    conflict_sides: tuple[EvidenceRef, ...] = Field(default=(), exclude_if=lambda v: not v)
    conclusions: tuple[Text, ...] = Field(default=(), exclude_if=lambda v: not v)


UnevaluatedReason = Literal[
    "derivation_off", "derivation_denied", "derivation_unavailable", "empty_profile"
]


class SufficiencyReport(Revision):
    """Record a sufficiency assessment, evidence, gaps and disclosure conditions."""

    prefix = "suf"
    task: TaskRef
    profile: ProfileRef | None = Field(default=None, exclude_if=lambda v: v is None)
    decision: Literal[
        "ready", "conditional", "blocked", "awaiting_input", "not_applicable", "not_evaluated"
    ]
    gaps: tuple[GapRef, ...]
    evidence: tuple[EvidenceRef, ...]
    conditions: tuple[Text, ...]
    stage: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    assessments: tuple[RequirementAssessment, ...] = Field(default=(), exclude_if=lambda v: not v)
    awaited_input: tuple[Text, ...] = Field(default=(), exclude_if=lambda v: not v)

    unevaluated_reason: UnevaluatedReason | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _decision(self) -> Self:
        if self.profile is None:
            if (
                "profile" in self.model_fields_set
                or self.decision != "not_evaluated"
                or self.unevaluated_reason
                not in {"derivation_off", "derivation_denied", "derivation_unavailable"}
                or self.gaps
                or self.evidence
                or self.assessments
                or self.conditions
                or self.awaited_input
            ):
                raise InvalidValue(
                    "An absent profile requires an empty unevaluated report and its reason."
                )
        elif self.unevaluated_reason is not None and (
            self.unevaluated_reason != "empty_profile" or self.decision != "not_evaluated"
        ):
            raise InvalidValue("The unevaluated reason must agree with the profile and decision.")
        if self.decision == "ready" and (self.gaps or self.conditions):
            raise InvalidValue("A ready report cannot carry gaps or conditions.")
        if self.decision == "conditional" and not self.conditions:
            raise InvalidValue("A conditional report needs a disclosed condition.")
        if self.decision in {"ready", "conditional"} and any(
            a.hard and (a.state == "gap" or a.gap is not None) for a in self.assessments
        ):
            raise InvalidValue("A hard gap precludes this decision.")
        return self


class EnrichmentRound(Value):
    """Record executed retrieval keys and their immutable plans."""

    keys: tuple[Digest, ...]
    plans: tuple[RetrievalPlanRef, ...]


class EnrichmentRun(Revision):
    """One terminal enrichment run with its ordered rounds and labelled spend."""

    prefix = "enr"
    task: TaskRef
    rounds: tuple[EnrichmentRound, ...]
    stop_reason: Literal[
        "sufficient",
        "awaiting_input",
        "deadline",
        "round_limit",
        "repeated_key",
        "budget_exhausted",
        "no_progress",
    ]
    elapsed_microseconds: Count
    spend: tuple[BudgetSpend, ...]


class RetrievalPlan(Revision):
    """Bound an evidence search by method, source, budget, filters and stop conditions."""

    prefix = "rtp"
    task: TaskRef
    sources: tuple[SourceRef, ...]
    methods: tuple[Literal["live", "lexical", "vector", "catalogue", "relation"], ...]
    query: Text
    filters: tuple[Predicate, ...]
    budget: BudgetRef
    stop_conditions: tuple[Text, ...]

    as_of: Instant | None = Field(default=None, exclude_if=lambda v: v is None)
    history: bool = Field(default=False, exclude_if=lambda v: not v)
    limit: Positive = Field(default=10, exclude_if=lambda v: v == 10)
    per_source_limit: Positive = Field(default=10, exclude_if=lambda v: v == 10)
    expansion_depth: Count = Field(default=0, exclude_if=lambda v: v == 0)
    verification_limit: Count = Field(default=0, exclude_if=lambda v: v == 0)
    deadline_seconds: Positive | None = Field(default=None, exclude_if=lambda v: v is None)
    catalogue_query: JsonObject | None = Field(default=None, exclude_if=lambda v: v is None)


class RetrievalResult(Revision):
    """Explain a hit or refusal from one source at a specific revision."""

    prefix = "rtr"
    plan: RetrievalPlanRef
    source: SourceRef
    access_decision: PolicyRef
    outcome: Literal["found", "empty", "inaccessible", "unavailable"]
    evidence: tuple[EvidenceRef, ...]
    score: Score | None = None

    object_ref: InformationRef | None = Field(default=None, exclude_if=lambda v: v is None)
    locator: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    method: Literal["lexical", "vector", "fused", "live", "catalogue", "relation"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    method_scores: tuple[tuple[Literal["lexical", "vector"], float], ...] = Field(
        default=(), exclude_if=lambda v: not v
    )
    standing: tuple[Literal["superseded", "revoked", "expired"], ...] = Field(
        default=(), exclude_if=lambda v: not v
    )
    notice_position: Count = Field(default=0, exclude_if=lambda v: v == 0)
    returned: Count = Field(default=0, exclude_if=lambda v: v == 0)
    shortfall: Count = Field(default=0, exclude_if=lambda v: v == 0)
    method_details: JsonObject | None = Field(default=None, exclude_if=lambda v: v is None)


class TokenUsage(Value):
    """Token count with an explicit measurement basis, or an unknown count."""

    basis: Literal["actual", "estimated", "unknown"]
    count: Count | None
    estimator: Text | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _measurement(self) -> Self:
        if (self.count is None) != (self.basis == "unknown"):
            raise InvalidValue("The token count must agree with its measurement basis.")
        if self.estimator is not None and self.basis != "estimated":
            raise InvalidValue("Only a token estimate can name an estimator.")
        return self


class ContextItem(Value):
    """Ordered, citable item with pinning, trust and compression information."""

    evidence: EvidenceRef
    citation: Text
    text: Text
    pinned: bool
    untrusted: bool
    classification: Classification
    compression: tuple[Text, ...] = ()
    object_ref: InformationRef | None = Field(default=None, exclude_if=lambda v: v is None)
    locator: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    kind: Literal["evidence", "conflict"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    standing: tuple[Standing, ...] = Field(default=(), exclude_if=lambda v: not v)
    tokens: TokenUsage | None = Field(default=None, exclude_if=lambda v: v is None)
    subjects: tuple[Text, ...] = Field(default=(), exclude_if=lambda v: not v)
    predicate: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    authority: AuthorityScope | None = Field(default=None, exclude_if=lambda v: v is None)
    knowledge: KnowledgeRef | None = Field(default=None, exclude_if=lambda v: v is None)


class ContextPackage(Revision):
    """Freeze the ordered items, token accounting and egress decision for a model input."""

    prefix = "ctx"
    task: TaskRef
    items: tuple[ContextItem, ...]
    tokens: TokenUsage
    classification: Classification
    egress_decision: PolicyRef
    stage: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    destination: AdapterRef | None = Field(default=None, exclude_if=lambda v: v is None)
    model_name: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    purpose: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    egress_resource: Ref | None = Field(default=None, exclude_if=lambda v: v is None)
    sufficiency_report: GateRef | None = Field(default=None, exclude_if=lambda v: v is None)
    predecessor: ContextRef | None = Field(default=None, exclude_if=lambda v: v is None)
    content_digest: Digest | None = Field(default=None, exclude_if=lambda v: v is None)
    policy_revision: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    specification: TaskSpecification | None = Field(default=None, exclude_if=lambda v: v is None)
    specification_origin: Literal["caller", "model", "unknown"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    conditions: tuple[ContextCondition, ...] = Field(default=(), exclude_if=lambda v: not v)
    open_gaps: tuple[ContextGap, ...] = Field(default=(), exclude_if=lambda v: not v)
    conflicts: tuple[ContextConflict, ...] = Field(default=(), exclude_if=lambda v: not v)
    omissions: tuple[ContextOmission, ...] = Field(default=(), exclude_if=lambda v: not v)
    render_format: StrategyVersion | None = Field(default=None, exclude_if=lambda v: v is None)
    strategies: tuple[StrategyVersion, ...] = Field(default=(), exclude_if=lambda v: not v)
    budget: ContextBudget | None = Field(default=None, exclude_if=lambda v: v is None)
    tokenizer: StrategyVersion | None = Field(default=None, exclude_if=lambda v: v is None)
    as_of: Instant | None = Field(default=None, exclude_if=lambda v: v is None)
    known_at: Instant | None = Field(default=None, exclude_if=lambda v: v is None)
    pins_required: Count | None = Field(default=None, exclude_if=lambda v: v is None)
    pins_retained: Count | None = Field(default=None, exclude_if=lambda v: v is None)
    relevant_tokens: TokenUsage | None = Field(default=None, exclude_if=lambda v: v is None)
    cached_tokens: TokenUsage | None = Field(default=None, exclude_if=lambda v: v is None)
    output_schema: JsonObject | None = Field(default=None, exclude_if=lambda v: v is None)


class ContextBlock(Value):
    """A persisted build refusal, safe to return without disclosing hidden gaps."""

    reason: Literal[
        "no_report",
        "decision",
        "stale",
        "budget",
        "classification",
        "egress",
        "unknown_count",
        "blank_text",
        "strategy",
    ]
    decision: GateDecision | None = None
    shortfall: TokenUsage | None = None


class ContextDiff(Revision):
    """Identify how a context revision differs from its predecessor."""

    prefix = "dif"
    previous: ContextRef
    current: ContextRef
    additions: tuple[Ref, ...]
    retentions: tuple[Ref, ...]
    removals: tuple[Ref, ...]
    replacements: tuple[tuple[Ref, Ref], ...]
    invalidations: tuple[Ref, ...]


class EmbeddingSegment(Value):
    """Identify a submitted stored segment without copying its text."""

    object_ref: InformationRef
    locator: Text


class DirectModelInput(Value):
    """Describe the source of a direct request. Stored embedding inputs travel by reference."""

    operation: Literal["completion", "token_count", "embedding"]
    segments: tuple[EmbeddingSegment, ...] = ()
    retrieval_plan: RetrievalPlanRef | None = None

    @model_validator(mode="after")
    def _references(self) -> Self:
        if (self.segments or self.retrieval_plan) and self.operation != "embedding":
            raise InvalidValue("Only a direct embedding input can describe retrieval references.")
        if self.segments and self.retrieval_plan:
            raise InvalidValue("An embedding input identifies either stored segments or a query.")
        return self


class ModelInputRecord(Revision):
    """Record the actual input when observable and name unobservable components."""

    model_config = ConfigDict(
        json_schema_extra={
            "oneOf": [
                {
                    "required": ["context"],
                    "properties": {"context": {"type": "object"}},
                    "not": {"required": ["direct"]},
                },
                {
                    "required": ["direct", "input_digest"],
                    "properties": {
                        "direct": {"type": "object"},
                        "input_digest": {"type": "string"},
                    },
                    "not": {"required": ["context"]},
                    "if": {
                        "properties": {
                            "direct": {"properties": {"operation": {"const": "embedding"}}}
                        }
                    },
                    "then": {"properties": {"observed_input": {"type": "null"}}},
                    "else": {"properties": {"observed_input": {"type": "string"}}},
                },
            ]
        }
    )

    prefix = "inp"
    context: ContextRef | None = Field(default=None, exclude_if=lambda value: value is None)
    observed_at: Instant
    observed_input: str | None
    input_digest: Digest | None
    unobservable: tuple[Text, ...]
    render_format: StrategyVersion | None = Field(default=None, exclude_if=lambda v: v is None)
    input_parts: JsonObject | None = Field(default=None, exclude_if=lambda v: v is None)
    reproduction: Literal["available", "erased"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    direct: DirectModelInput | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _input_form(self) -> Self:
        if (self.context is None) == (self.direct is None) or (
            {"context", "direct"} <= self.model_fields_set
        ):
            raise InvalidValue("Supply exactly one context reference or direct input description.")
        if self.direct is None:
            return self
        if self.input_digest is None:
            raise InvalidValue("A direct input requires a digest of the submitted content.")
        if (self.direct.operation == "embedding") != (self.observed_input is None):
            raise InvalidValue("Embedding inputs use references and completion inputs use text.")
        references = [segment.object_ref for segment in self.direct.segments]
        if self.direct.retrieval_plan is not None:
            references.append(self.direct.retrieval_plan)
        if any(ref.tenant != self.tenant for ref in references):
            raise InvalidValue("A direct input cannot reference another tenant.")
        return self
