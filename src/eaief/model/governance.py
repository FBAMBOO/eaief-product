"""Reasoning, actions, knowledge governance, collaboration and audit records."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Discriminator, Field, Tag, model_validator

from eaief.kernel.context import ControlMode
from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import parse_id
from eaief.kernel.refs import Ref

from .base import Count, Digest, Instant, JsonObject, Positive, Revision, Text, Value
from .budget import Amount, Basis, DecimalText, Dimension, Level
from .context import StrategyVersion
from .information import Classification, EpistemicStatus, LifecycleStatus
from .references import (
    ActionIntentRef,
    AdapterRef,
    ApprovalRef,
    ApprovalRequestRef,
    BudgetRef,
    CapabilityRef,
    ClaimAssessmentRef,
    ClaimRef,
    ContextRef,
    DeliveryRef,
    EvidenceRef,
    ExecutionRef,
    GapRef,
    InputRecordRef,
    KnowledgeRef,
    ObservationRef,
    PlanRef,
    PolicyRef,
    RequirementRef,
    TaskRef,
    ValidationRef,
)
from .state_machines import ApprovalState, ExecutionState, KnowledgeState, transition
from .tasks import TokenUsage
from .verification import (
    AbsentClaim,
    AnswerSpan,
    BlankAnswer,
    CheckReason,
    CitedValue,
    ClaimPresence,
    DeliveryEdit,
    Disposition,
    Outcome,
    Proposition,
    VerifierResult,
)


class Claim(Revision):
    """An explicit conclusion about one or more subjects with its cited evidence."""

    prefix = "clm"
    subjects: tuple[Text, ...]
    predicate: Text
    conclusion: Text
    citations: tuple[EvidenceRef, ...]
    material: bool
    epistemic_status: EpistemicStatus
    lifecycle_status: LifecycleStatus

    observation: ObservationRef | None = Field(default=None, exclude_if=lambda v: v is None)
    span: AnswerSpan | None = Field(default=None, exclude_if=lambda v: v is None)
    proposition: Proposition | None = Field(default=None, exclude_if=lambda v: v is None)
    source_spans: tuple[CitedValue, ...] = Field(default=(), exclude_if=lambda v: not v)
    cited_gap: GapRef | None = Field(default=None, exclude_if=lambda v: v is None)
    requirement: RequirementRef | None = Field(default=None, exclude_if=lambda v: v is None)


class ClaimAssessment(Revision):
    """Record the evidence, identity, authority, finality and support checks on a claim."""

    prefix = "asm"
    claim: ClaimRef
    witnesses: tuple[EvidenceRef, ...]
    identity_matches: bool
    authoritative: bool
    final_in_force: bool
    conclusion_supported: bool
    competing_evidence: tuple[EvidenceRef, ...]
    outcome: Outcome

    check_reasons: tuple[CheckReason, ...] = Field(default=(), exclude_if=lambda v: not v)
    verifiers: tuple[VerifierResult, ...] = Field(default=(), exclude_if=lambda v: not v)
    as_of: Instant | None = Field(default=None, exclude_if=lambda v: v is None)
    known_at: Instant | None = Field(default=None, exclude_if=lambda v: v is None)
    gap_witness: GapRef | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _supported(self) -> Self:
        if self.outcome == "supported" and not (
            (
                (self.witnesses and self.gap_witness is None and self.final_in_force)
                or (self.gap_witness is not None and not self.witnesses and not self.final_in_force)
            )
            and self.identity_matches
            and self.authoritative
            and self.conclusion_supported
            and not self.competing_evidence
        ):
            raise InvalidValue(
                "A supported assessment requires a witness and every supporting check."
            )
        return self


class ReasoningCertificate(Revision):
    """Bind premises, counterevidence, procedure and parameters to a conclusion."""

    prefix = "crt"
    premises: tuple[Ref, ...]
    counterevidence: tuple[EvidenceRef, ...]
    procedure: Ref
    parameters_digest: Digest
    result: Ref

    method: StrategyVersion | None = Field(default=None, exclude_if=lambda v: v is None)
    replay_inputs: JsonObject | None = Field(default=None, exclude_if=lambda v: v is None)


class Validation(Revision):
    """Describe what was checked, the outcome and its witnesses."""

    prefix = "val"
    target: Ref
    outcome: Literal["passed", "failed", "unknown"]
    evidence: tuple[EvidenceRef, ...]
    detail: Text

    assessments: tuple[ClaimAssessmentRef, ...] = Field(default=(), exclude_if=lambda v: not v)
    certificates: tuple[Ref, ...] = Field(default=(), exclude_if=lambda v: not v)
    disposition: Disposition | None = Field(default=None, exclude_if=lambda v: v is None)


class Delivery(Revision):
    """Preserve the raw answer and the independently observable delivered answer."""

    prefix = "dlv"
    task: TaskRef
    raw_answer: Text
    delivered_answer: Text | None
    disposition: Disposition
    assessments: tuple[ClaimAssessmentRef, ...]
    reasons: tuple[Text, ...]

    observation: ObservationRef | None = Field(default=None, exclude_if=lambda v: v is None)
    input_record: InputRecordRef | None = Field(default=None, exclude_if=lambda v: v is None)
    context: ContextRef | None = Field(default=None, exclude_if=lambda v: v is None)
    validation: ValidationRef | None = Field(default=None, exclude_if=lambda v: v is None)
    decision: PolicyRef | None = Field(default=None, exclude_if=lambda v: v is None)
    classification: Classification | None = Field(default=None, exclude_if=lambda v: v is None)
    previous: DeliveryRef | None = Field(default=None, exclude_if=lambda v: v is None)
    edits: tuple[DeliveryEdit, ...] = Field(default=(), exclude_if=lambda v: not v)
    marking_format: StrategyVersion | None = Field(default=None, exclude_if=lambda v: v is None)
    gaps: tuple[GapRef, ...] = Field(default=(), exclude_if=lambda v: not v)
    check_reasons: tuple[CheckReason, ...] = Field(default=(), exclude_if=lambda v: not v)
    claim_presence: tuple[ClaimPresence, ...] = Field(default=(), exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def _disposition(self) -> Self:
        if self.disposition == "released" and self.delivered_answer != self.raw_answer:
            raise InvalidValue("A released answer must equal the raw answer.")
        if self.disposition == "qualified" and self.delivered_answer is None:
            raise InvalidValue("A qualified delivery needs an answer.")
        if self.disposition in ("withheld", "escalated") and self.delivered_answer is not None:
            raise InvalidValue("A withheld or escalated answer cannot be delivered.")
        return self


class BlankOutputDelivery(Revision):
    """A separately addressed decision for a blank terminal observation, in the delivery lineage."""

    prefix = "dlv"
    answer_form: Literal["blank_observation"]
    task: TaskRef
    observation: ObservationRef
    input_record: InputRecordRef
    context: ContextRef
    classification: Classification
    validation: ValidationRef
    decision: PolicyRef
    previous: DeliveryRef | None = None
    raw: BlankAnswer
    disposition: Literal["withheld", "escalated"]
    assessments: tuple[ClaimAssessmentRef, ...] = Field(min_length=1)
    check_reason: Literal["blank_model_output"]
    claim_presence: tuple[AbsentClaim, ...] = Field(min_length=1)
    gaps: tuple[GapRef, ...] = ()

    @property
    def raw_answer(self) -> str:
        return self.raw.raw_answer

    @property
    def delivered_answer(self) -> None:
        return None


def _delivery_form(value: object) -> object:
    if isinstance(value, dict):
        return value.get("answer_form", "ordinary")
    if isinstance(value, Delivery):
        return "ordinary"
    return getattr(value, "answer_form", None)


class DeliveryRecord(Value):
    """Decode historical ordinary records and newly stored decisions without trial parsing."""

    decision: Annotated[
        Annotated[Delivery, Tag("ordinary")]
        | Annotated[BlankOutputDelivery, Tag("blank_observation")],
        Discriminator(_delivery_form),
    ]


class Capability(Revision):
    """Describe a tool's schemas, effects, required permissions and idempotency."""

    prefix = "cap"
    name: Text
    input_schema: JsonObject
    output_schema: JsonObject
    effect: Literal[
        "none", "read", "reversible_write", "irreversible_write", "external_communication"
    ]
    permissions: tuple[Text, ...]
    cost_unit: Text
    supports_idempotency: bool
    adapter: AdapterRef | None = Field(default=None, exclude_if=lambda value: value is None)
    supported_operations: (
        tuple[Literal["status", "readback", "cancel", "compensate"], ...] | None
    ) = Field(default=None, exclude_if=lambda value: value is None)


class PlanStep(Value):
    """Name a step, its dependencies, capability, controls and acceptance criteria."""

    key: Text
    capability: CapabilityRef
    dependencies: tuple[Text, ...]
    criteria: tuple[Text, ...]
    control_points: tuple[Text, ...]


class Plan(Revision):
    """Version a task's plan and its dependency graph."""

    prefix = "pln"
    task: TaskRef
    steps: tuple[PlanStep, ...]
    previous: PlanRef | None = None


class ActionIntent(Revision):
    """Bind the intended target, parameters and expected effect to a plan revision."""

    prefix = "act"
    task: TaskRef
    plan: PlanRef
    capability: CapabilityRef
    target: Ref
    parameters: JsonObject
    expected_effect: Digest
    idempotency_key: Text
    step: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    data_classification: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    scope: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    action_digest: Digest | None = Field(default=None, exclude_if=lambda value: value is None)


class PolicyDecision(Revision):
    """Record the policy epoch, rule matches, effect and obligations."""

    prefix = "pol"
    principal: Text
    action: Text
    resource: Ref
    effect: Literal["permit", "deny", "permit_with_obligations"]
    policy_epoch: Text
    rules: tuple[Text, ...]
    obligations: tuple[Text, ...]


class ApprovalBinding(Value):
    """Bind the intent content, plan revision and policy decision being approved."""

    intent_digest: Digest
    plan: PlanRef
    policy_decision: PolicyRef


class ApprovalRequest(Revision):
    """Identify the bound action, eligible approvers, quorum and expiration."""

    prefix = "arq"
    binding: ApprovalBinding
    requester: Text
    approvers: tuple[Text, ...]
    quorum: Positive
    expires_at: Instant
    state: ApprovalState | None = Field(default=None, exclude_if=lambda value: value is None)
    approval_policy_digest: Digest | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def _quorum(self) -> Self:
        if len(set(self.approvers)) != len(self.approvers) or self.quorum > len(self.approvers):
            raise InvalidValue("A quorum requires enough distinct eligible approvers.")
        return self


class Approval(Revision):
    """Record an approver's decision about exactly one binding."""

    prefix = "apr"
    request: ApprovalRequestRef
    binding: ApprovalBinding
    approver: Text
    state: ApprovalState
    reason: Text | None = Field(default=None, exclude_if=lambda value: value is None)


class Execution(Revision):
    """Journal a fenced attempt against a plan and idempotency key."""

    prefix = "exe"
    intent: ActionIntentRef
    plan: PlanRef
    decision: PolicyRef
    approvals: tuple[ApprovalRef, ...]
    state: ExecutionState
    idempotency_key: Text
    fence: Positive
    reason: (
        Literal[
            "schema_invalid",
            "descriptor_mismatch",
            "discovery_failed",
            "approval_invalid",
            "approval_consumed",
            "egress_denied",
            "budget_denied",
            "secret_unavailable",
            "stale_fence",
            "target_refused",
            "invalid_result",
            "transport_uncertain",
            "readback_unavailable",
            "no_effect_observed",
            "effect_differs",
            "compensation_unsupported",
        ]
        | None
    ) = Field(default=None, exclude_if=lambda value: value is None)
    owner: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    lease_expires_at: Instant | None = Field(default=None, exclude_if=lambda value: value is None)
    compensates: ExecutionRef | None = Field(default=None, exclude_if=lambda value: value is None)
    output: JsonObject | None = Field(default=None, exclude_if=lambda value: value is None)


class Receipt(Revision):
    """Describe the effect observed at readback and the evidence for it."""

    prefix = "rcp"
    execution: ExecutionRef
    observed_at: Instant
    effect_digest: Digest
    evidence: tuple[EvidenceRef, ...]
    expected_effect: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    comparison: Literal["match", "different", "absent"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class KnowledgeItem(Revision):
    """A governed claim with supporting evidence and lifecycle dependencies."""

    prefix = "knw"
    claim: ClaimRef
    evidence: tuple[EvidenceRef, ...]
    dependencies: tuple[Ref, ...]
    state: KnowledgeState
    series: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    scope: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    knowledge_class: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    valid_from: Instant | None = Field(default=None, exclude_if=lambda v: v is None)
    valid_until: Instant | None = Field(default=None, exclude_if=lambda v: v is None)
    content_digest: Digest | None = Field(default=None, exclude_if=lambda v: v is None)


class KnowledgeTransition(Revision):
    """Record a legal lifecycle change and the reviews that support it."""

    prefix = "knt"
    item: KnowledgeRef
    previous: KnowledgeState
    current: KnowledgeState
    reviews: tuple[Ref, ...]
    reason: Text

    @model_validator(mode="after")
    def _legal(self) -> Self:
        transition("knowledge", self.previous, self.current)
        return self


class Feedback(Revision):
    """Attach feedback and evidence to a task or artefact."""

    prefix = "fbk"
    target: Ref
    category: Text
    detail: Text
    evidence: tuple[EvidenceRef, ...]


class InvalidationEffect(Value):
    """Track application of a notice to one exact target."""

    target: Ref
    operation: Text
    status: Text


class InvalidationNotice(Revision):
    """Name the affected revisions, triggering dependency and reason."""

    prefix = "inv"
    cause: Ref
    affected: tuple[Ref, ...]
    reason: Text
    effects: tuple[InvalidationEffect, ...] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )


class Hold(Revision):
    """Prevent removal of the target and required support while the hold applies."""

    prefix = "hld"
    target: Ref
    reason: Text
    expires_at: Instant | None = None
    released_at: Instant | None = Field(default=None, exclude_if=lambda v: v is None)
    released_by: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    release_reason: Text | None = Field(default=None, exclude_if=lambda v: v is None)


class Handoff(Revision):
    """Transfer bounded responsibility and context between principals."""

    prefix = "hnd"
    task: TaskRef
    sender: Text
    recipient: Text
    scope: tuple[Text, ...]
    context: ContextRef
    expires_at: Instant
    status: Literal["offered", "accepted", "declined", "expired", "revoked"]


class AdapterManifest(Revision):
    """Declare an adapter's capabilities, supported modes and observation limits."""

    prefix = "adp"
    name: Text
    version: Text
    port: Text
    capabilities: tuple[Text, ...]
    control_modes: tuple[ControlMode, ...]
    observable_fields: tuple[Text, ...]
    limitations: tuple[Text, ...]

    dimension: Positive | None = Field(default=None, exclude_if=lambda value: value is None)


class ObservationCost(Value):
    """Exact configured charge and its token basis for one model call."""

    basis: Literal["actual", "estimated", "unknown"]
    amount: Decimal | None
    currency: Text | None
    effective: date | None

    @model_validator(mode="after")
    def _known_cost(self) -> Self:
        if (self.basis == "unknown") != (self.amount is None) or (
            (self.currency is None) != (self.effective is None)
            or (self.amount is not None and (self.amount < 0 or self.currency is None))
        ):
            raise InvalidValue("The observed charge must agree with its basis and tariff.")
        return self


def _prior_provider_refusal(attempt: JsonObject) -> bool:
    values = attempt.unpack()
    decision, status = values.get("decision"), values.get("status")
    if not isinstance(decision, str):
        return False
    parse_id(decision, expected_prefix=PolicyDecision.prefix)
    return (
        set(values) == {"status", "outcome", "retry_reason", "decision", "usage_basis"}
        and type(status) is int
        and 400 <= status < 600
        and values["outcome"] == "retryable_status"
        and values["retry_reason"] == "transient_provider_status"
        and values["usage_basis"] == "unknown"
    )


class ModelCallDetails(Value):
    """Describe the lifecycle and measured outcome of one logical provider call."""

    state: Literal["incomplete", "completed", "failed", "denied", "cancelled", "timed_out"]
    adapter: Text
    adapter_version: Text
    classification: Text | None
    reported_model: Text | None
    prompt_tokens: TokenUsage
    completion_tokens: TokenUsage
    cost: ObservationCost
    finish_reason: Text | None
    attempts: tuple[JsonObject, ...]
    elapsed_seconds: float = Field(ge=0, allow_inf_nan=False)
    tool_calls: tuple[JsonObject, ...]
    trust: Literal["untrusted"] = "untrusted"

    total_tokens: TokenUsage | None = Field(default=None, exclude_if=lambda value: value is None)
    output_complete: bool | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _incomplete(self) -> Self:
        if self.output_complete is not None and self.output_complete != (self.state == "completed"):
            raise InvalidValue("The completeness of the output must agree with the call state.")
        if self.state == "incomplete" and (
            self.tool_calls
            or (self.total_tokens is not None and self.total_tokens.basis != "unknown")
            or any(not _prior_provider_refusal(attempt) for attempt in self.attempts)
            or self.finish_reason is not None
            or self.reported_model is not None
            or self.prompt_tokens.basis != "unknown"
            or self.completion_tokens.basis != "unknown"
            or self.cost.basis != "unknown"
        ):
            raise InvalidValue(
                "An incomplete reservation has no confirmed provider result or usage."
            )
        return self


class ModelObservation(Revision):
    """Identify the model input and output and explain limits on observation."""

    prefix = "obs"
    model: Text
    input_record: InputRecordRef
    output: str | None
    unobservable: tuple[Text, ...]
    egress_decision: PolicyRef | None = Field(default=None, exclude_if=lambda value: value is None)
    call: ModelCallDetails | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _reservation(self) -> Self:
        if self.call is not None:
            if self.egress_decision is None:
                raise InvalidValue("A provider observation requires its egress decision.")
            if self.call.state == "incomplete" and self.output is not None:
                raise InvalidValue("An incomplete reservation cannot contain delivered output.")
        return self


class AuditRecord(Revision):
    """Bind an actor, action and outcome to the preceding audit digest."""

    prefix = "aud"
    actor: Text
    action: Text
    resource: Ref
    outcome: Text
    decision: PolicyRef
    previous_digest: Digest | None


class PolicyAuditRecord(AuditRecord):
    """Chain the exact rule, policy revision and evaluation evidence for a decision or change."""

    details: JsonObject


class Budget(Revision):
    """Define a hard resource limit for a task or stage in a named unit."""

    prefix = "bdg"
    owner: Ref
    dimension: Text
    unit: Text
    limit: Count
    level: Level = Field(default="task", exclude_if=lambda v: v == "task")
    stage: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    exact_limit: DecimalText | None = Field(default=None, exclude_if=lambda v: v is None)
    unlimited: bool = Field(default=False, exclude_if=lambda v: not v)


class Reservation(Revision):
    """Reserve units against a ledger until settlement or expiry."""

    prefix = "rsv"
    budget: BudgetRef
    amount: Count
    expires_at: Instant
    state: Literal["reserved", "settled", "expired"]
    budgets: tuple[BudgetRef, ...] = Field(default=(), exclude_if=lambda v: not v)
    task: TaskRef | None = Field(default=None, exclude_if=lambda v: v is None)
    stage: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    dimension: Dimension | None = Field(default=None, exclude_if=lambda v: v is None)
    unit: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    exact_amount: DecimalText | None = Field(default=None, exclude_if=lambda v: v is None)
    observed: Amount | None = Field(default=None, exclude_if=lambda v: v is None)
    basis: Basis | None = Field(default=None, exclude_if=lambda v: v is None)
    late: bool = Field(default=False, exclude_if=lambda v: not v)
    overrun: bool = Field(default=False, exclude_if=lambda v: not v)


class Tenant(Revision):
    """Identify a tenant and its display name."""

    prefix = "ten"
    name: Text


class Principal(Revision):
    """Identify an actor, its roles and policy attributes within a tenant."""

    prefix = "pri"
    name: Text
    roles: tuple[Text, ...]
    attributes: JsonObject


class KnowledgeReview(Revision):
    """Bind a person's vote to a destination, content and supporting records."""

    prefix = "krv"
    item: KnowledgeRef
    destination: KnowledgeState
    content_digest: Digest
    reviewer: Text
    policy: PolicyRef
    proofs: tuple[Ref, ...]
    decision: Text


class KnowledgeFlag(Revision):
    """Record a review obligation and its resolution."""

    prefix = "kfl"
    target: Ref
    notice: Ref
    status: Text
    outcome: Text | None = None


class KnowledgeDeletion(Revision):
    """Retain the basis of removal separately from lifecycle history."""

    prefix = "kdl"
    item: KnowledgeRef
    reason: Text


class LearnRecord(Revision):
    """Record the outcome of learning from one terminal delivery."""

    prefix = "klr"
    task: TaskRef
    delivery: DeliveryRef
    feedback: tuple[Ref, ...]
    proposals: tuple[KnowledgeRef, ...]
    status: Text
    evaluation: Text
