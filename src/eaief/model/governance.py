"""Reasoning, actions, knowledge governance, collaboration and audit records."""

from typing import Literal, Self

from pydantic import model_validator

from eaief.kernel.context import ControlMode
from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref

from .base import Count, Digest, Instant, JsonObject, Positive, Revision, Text, Value
from .information import EpistemicStatus, LifecycleStatus
from .state_machines import ApprovalState, ExecutionState, KnowledgeState, transition


class Claim(Revision):
    """An explicit conclusion about one or more subjects with its cited evidence."""

    prefix = "clm"
    subjects: tuple[Text, ...]
    predicate: Text
    conclusion: Text
    citations: tuple[Ref, ...]
    material: bool
    epistemic_status: EpistemicStatus
    lifecycle_status: LifecycleStatus


class ClaimAssessment(Revision):
    """Record the evidence, identity, authority, finality and support checks on a claim."""

    prefix = "asm"
    claim: Ref
    witnesses: tuple[Ref, ...]
    identity_matches: bool
    authoritative: bool
    final_in_force: bool
    conclusion_supported: bool
    competing_evidence: tuple[Ref, ...]
    outcome: Literal["supported", "unsupported", "contradicted", "not_verifiable"]


class ReasoningCertificate(Revision):
    """Bind premises, counterevidence, procedure and parameters to a conclusion."""

    prefix = "crt"
    premises: tuple[Ref, ...]
    counterevidence: tuple[Ref, ...]
    procedure: Ref
    parameters_digest: Digest
    result: Ref


class Validation(Revision):
    """Describe what was checked, the outcome and its witnesses."""

    prefix = "val"
    target: Ref
    outcome: Literal["passed", "failed", "unknown"]
    evidence: tuple[Ref, ...]
    detail: Text


class Delivery(Revision):
    """Preserve the raw answer and the independently observable delivered answer."""

    prefix = "dlv"
    task: Ref
    raw_answer: Text
    delivered_answer: Text | None
    disposition: Literal["released", "qualified", "withheld", "escalated"]
    assessments: tuple[Ref, ...]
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
    capability: Ref
    dependencies: tuple[Text, ...]
    criteria: tuple[Text, ...]
    control_points: tuple[Text, ...]


class Plan(Revision):
    """Version a task's plan and its dependency graph."""

    prefix = "pln"
    task: Ref
    steps: tuple[PlanStep, ...]
    previous: Ref | None = None


class ActionIntent(Revision):
    """Bind the intended target, parameters and expected effect to a plan revision."""

    prefix = "act"
    task: Ref
    plan: Ref
    capability: Ref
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
    plan: Ref
    policy_decision: Ref


class ApprovalRequest(Revision):
    """Identify the bound action, eligible approvers, quorum and expiration."""

    prefix = "arq"
    binding: ApprovalBinding
    requester: Text
    approvers: tuple[Text, ...]
    quorum: Positive
    expires_at: Instant


class Approval(Revision):
    """Record an approver's decision about exactly one binding."""

    prefix = "apr"
    request: Ref
    binding: ApprovalBinding
    approver: Text
    state: ApprovalState


class Execution(Revision):
    """Journal a fenced attempt against a plan and idempotency key."""

    prefix = "exe"
    intent: Ref
    plan: Ref
    decision: Ref
    approvals: tuple[Ref, ...]
    state: ExecutionState
    idempotency_key: Text
    fence: Positive


class Receipt(Revision):
    """Describe the effect observed at readback and the evidence for it."""

    prefix = "rcp"
    execution: Ref
    observed_at: Instant
    effect_digest: Digest
    evidence: tuple[Ref, ...]


class KnowledgeItem(Revision):
    """A governed claim with supporting evidence and lifecycle dependencies."""

    prefix = "knw"
    claim: Ref
    evidence: tuple[Ref, ...]
    dependencies: tuple[Ref, ...]
    state: KnowledgeState


class KnowledgeTransition(Revision):
    """Record a legal lifecycle change and the reviews that support it."""

    prefix = "knt"
    item: Ref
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
    evidence: tuple[Ref, ...]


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
    task: Ref
    sender: Text
    recipient: Text
    scope: tuple[Text, ...]
    context: Ref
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


class ModelObservation(Revision):
    """Identify the model input and output and explain limits on observation."""

    prefix = "obs"
    model: Text
    input_record: Ref
    output: str | None
    unobservable: tuple[Text, ...]


class AuditRecord(Revision):
    """Bind an actor, action and outcome to the preceding audit digest."""

    prefix = "aud"
    actor: Text
    action: Text
    resource: Ref
    outcome: Text
    decision: Ref
    previous_digest: Digest | None


class Budget(Revision):
    """Define a hard resource limit for a task or stage in a named unit."""

    prefix = "bdg"
    owner: Ref
    dimension: Text
    unit: Text
    limit: Count


class Reservation(Revision):
    """Reserve units against a ledger until settlement or expiry."""

    prefix = "rsv"
    budget: Ref
    amount: Count
    expires_at: Instant
    state: Literal["reserved", "settled", "expired"]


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
