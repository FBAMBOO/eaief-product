"""Reasoning, actions, knowledge governance, collaboration and audit records."""

from datetime import date
from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, model_validator

from eaief.kernel.context import ControlMode
from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import parse_id
from eaief.kernel.refs import Ref

from .base import Count, Digest, Instant, JsonObject, Positive, Revision, Text, Value
from .budget import Amount, Basis, DecimalText, Dimension, Level
from .information import EpistemicStatus, LifecycleStatus
from .references import (
    ActionIntentRef,
    ApprovalRef,
    ApprovalRequestRef,
    BudgetRef,
    CapabilityRef,
    ClaimAssessmentRef,
    ClaimRef,
    ContextRef,
    EvidenceRef,
    ExecutionRef,
    InputRecordRef,
    KnowledgeRef,
    PlanRef,
    PolicyRef,
    TaskRef,
)
from .state_machines import ApprovalState, ExecutionState, KnowledgeState, transition
from .tasks import TokenUsage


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
    outcome: Literal["supported", "unsupported", "contradicted", "not_verifiable"]

    @model_validator(mode="after")
    def _supported(self) -> Self:
        if self.outcome == "supported" and not (
            self.witnesses
            and self.identity_matches
            and self.authoritative
            and self.final_in_force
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


class Validation(Revision):
    """Describe what was checked, the outcome and its witnesses."""

    prefix = "val"
    target: Ref
    outcome: Literal["passed", "failed", "unknown"]
    evidence: tuple[EvidenceRef, ...]
    detail: Text


class Delivery(Revision):
    """Preserve the raw answer and the independently observable delivered answer."""

    prefix = "dlv"
    task: TaskRef
    raw_answer: Text
    delivered_answer: Text | None
    disposition: Literal["released", "qualified", "withheld", "escalated"]
    assessments: tuple[ClaimAssessmentRef, ...]
    reasons: tuple[Text, ...]

    @model_validator(mode="after")
    def _disposition(self) -> Self:
        if self.disposition == "released" and self.delivered_answer != self.raw_answer:
            raise InvalidValue("A released answer must equal the raw answer.")
        if self.disposition == "qualified" and self.delivered_answer is None:
            raise InvalidValue("A qualified delivery needs an answer.")
        if self.disposition in ("withheld", "escalated") and self.delivered_answer is not None:
            raise InvalidValue("A withheld or escalated answer cannot be delivered.")
        return self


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


class Receipt(Revision):
    """Describe the effect observed at readback and the evidence for it."""

    prefix = "rcp"
    execution: ExecutionRef
    observed_at: Instant
    effect_digest: Digest
    evidence: tuple[EvidenceRef, ...]


class KnowledgeItem(Revision):
    """A governed claim with supporting evidence and lifecycle dependencies."""

    prefix = "knw"
    claim: ClaimRef
    evidence: tuple[EvidenceRef, ...]
    dependencies: tuple[Ref, ...]
    state: KnowledgeState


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


class InvalidationNotice(Revision):
    """Name the affected revisions, triggering dependency and reason."""

    prefix = "inv"
    cause: Ref
    affected: tuple[Ref, ...]
    reason: Text


class Hold(Revision):
    """Prevent ordinary use or removal of a revision while a hold applies."""

    prefix = "hld"
    target: Ref
    reason: Text
    expires_at: Instant | None = None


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
