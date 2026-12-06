"""Typed command requests. Executing them and claiming idempotency are service concerns."""

from typing import Literal

from pydantic import Field

from eaief.kernel.refs import Ref

from .base import Digest, Instant, Positive, Revision, Text
from .context import ContextBudget
from .governance import ActionIntent, ApprovalBinding, Capability, Handoff, Plan
from .information import AuthorityScope, InformationObject, Relation
from .payloads import TypeDefinition
from .references import (
    AdapterRef,
    ApprovalRef,
    ApprovalRequestRef,
    ClaimRef,
    ConflictRef,
    EvidenceRef,
    ExecutionRef,
    HandoffRef,
    KnowledgeRef,
    PlanRef,
    PromptRef,
    RequirementRef,
    SourceRef,
    TaskRef,
    ValidationRef,
)
from .tasks import Requirement


class Command(Revision):
    """Identify an immutable command and the caller's idempotency key."""

    prefix = "cmd"
    idempotency_key: Text


class CreateTask(Command):
    """Request intake of a prompt and task envelope."""

    kind: Literal["create_task"] = "create_task"
    prompt: PromptRef
    request: Ref


class ClarifyTask(Command):
    """Supply an answer to an outstanding task question."""

    kind: Literal["clarify_task"] = "clarify_task"
    task: TaskRef
    question: Text
    answer: Text


class CancelTask(Command):
    """Cancel a task with a recorded reason."""

    kind: Literal["cancel_task"] = "cancel_task"
    task: TaskRef
    reason: Text


class ResumeTask(Command):
    """Request resumption of a task after its guards are rechecked."""

    kind: Literal["resume_task"] = "resume_task"
    task: TaskRef
    reason: Text


class RegisterSource(Command):
    """Request registration of a connector under assigned authority."""

    kind: Literal["register_source"] = "register_source"
    connector: Text
    authority: AuthorityScope
    configuration: Ref


class RefreshSource(Command):
    """Request a new observation of a registered source."""

    kind: Literal["refresh_source"] = "refresh_source"
    source: SourceRef
    reason: Text


class RevokeSource(Command):
    """Withdraw the source from future use."""

    kind: Literal["revoke_source"] = "revoke_source"
    source: SourceRef
    reason: Text


class RegisterType(Command):
    """Register the exact schema revision to be used for payloads."""

    kind: Literal["register_type"] = "register_type"
    definition: TypeDefinition


class ProposeInformation(Command):
    """Propose a schema-validated information revision."""

    kind: Literal["propose_information"] = "propose_information"
    information: InformationObject


class ProposeRelation(Command):
    """Submit an evidenced relationship."""

    kind: Literal["propose_relation"] = "propose_relation"
    relation: Relation


class ResolveConflict(Command):
    """Select evidenced revisions to resolve a named conflict."""

    kind: Literal["resolve_conflict"] = "resolve_conflict"
    conflict: ConflictRef
    chosen: tuple[Ref, ...]
    evidence: tuple[EvidenceRef, ...]
    reason: Text


class ProposeRequirements(Command):
    """Propose evidence requirements for a task."""

    kind: Literal["propose_requirements"] = "propose_requirements"
    task: TaskRef
    requirements: tuple[Requirement, ...]


class ReportGap(Command):
    """Identify an unmet requirement and describe the gap."""

    kind: Literal["report_gap"] = "report_gap"
    task: TaskRef
    requirement: RequirementRef
    detail: Text


class EvaluateGate(Command):
    """Request a sufficiency assessment at a stage."""

    kind: Literal["evaluate_gate"] = "evaluate_gate"
    task: TaskRef
    stage: Text


class SearchInformation(Command):
    """Search named sources under a bounded result limit."""

    kind: Literal["search_information"] = "search_information"
    query: Text
    sources: tuple[SourceRef, ...]
    limit: Positive


class ProjectContext(Command):
    """Project a context for a task and named adapter."""

    kind: Literal["project_context"] = "project_context"
    task: TaskRef
    stage: Text
    adapter: AdapterRef
    budget: ContextBudget | None = Field(default=None, exclude_if=lambda v: v is None)


class ProposePlan(Command):
    """Submit an immutable proposed plan."""

    kind: Literal["propose_plan"] = "propose_plan"
    plan: Plan


class ValidatePlan(Command):
    """Request validation against a test profile."""

    kind: Literal["validate_plan"] = "validate_plan"
    plan: PlanRef
    profile: Ref


class RegisterCapability(Command):
    """Register a capability descriptor for an adapter."""

    kind: Literal["register_capability"] = "register_capability"
    capability: Capability
    adapter: AdapterRef


class RequestApproval(Command):
    """Ask for approval of a digest-bound action."""

    kind: Literal["request_approval"] = "request_approval"
    binding: ApprovalBinding
    reason: Text


class DecideApproval(Command):
    """Record a decision on a particular pending binding."""

    kind: Literal["decide_approval"] = "decide_approval"
    request: ApprovalRequestRef
    binding_digest: Digest
    decision: Literal["approved", "rejected"]
    reason: Text


class RevokeApproval(Command):
    """Withdraw an approval with an explicit reason."""

    kind: Literal["revoke_approval"] = "revoke_approval"
    approval: ApprovalRef
    reason: Text


class RequestExecution(Command):
    """Request one fenced execution of a bound intent."""

    kind: Literal["request_execution"] = "request_execution"
    intent: ActionIntent


class ReconcileExecution(Command):
    """Request readback for an execution with uncertain effect."""

    kind: Literal["reconcile_execution"] = "reconcile_execution"
    execution: ExecutionRef
    reason: Text


class RequestCompensation(Command):
    """Propose a compensating intent for a prior attempt."""

    kind: Literal["request_compensation"] = "request_compensation"
    execution: ExecutionRef
    compensation: ActionIntent
    reason: Text


class HandoffTask(Command):
    """Propose a scoped transfer of responsibility."""

    kind: Literal["handoff_task"] = "handoff_task"
    handoff: Handoff


class AcceptHandoff(Command):
    """Accept the offered handoff."""

    kind: Literal["accept_handoff"] = "accept_handoff"
    handoff: HandoffRef
    reason: Text


class SubmitFeedback(Command):
    """Record feedback and its supporting evidence."""

    kind: Literal["submit_feedback"] = "submit_feedback"
    target: Ref
    detail: Text
    evidence: tuple[EvidenceRef, ...]


class ProposeKnowledge(Command):
    """Nominate an evidenced claim for governed use."""

    kind: Literal["propose_knowledge"] = "propose_knowledge"
    claim: ClaimRef
    evidence: tuple[EvidenceRef, ...]


class VerifyKnowledge(Command):
    """Request verification of a knowledge revision."""

    kind: Literal["verify_knowledge"] = "verify_knowledge"
    item: KnowledgeRef
    profile: Ref


class AcceptKnowledge(Command):
    """Accept a particular knowledge digest."""

    kind: Literal["accept_knowledge"] = "accept_knowledge"
    item: KnowledgeRef
    content_digest: Digest
    reason: Text


class PublishKnowledge(Command):
    """Publish an accepted knowledge revision."""

    kind: Literal["publish_knowledge"] = "publish_knowledge"
    item: KnowledgeRef
    content_digest: Digest
    reason: Text


class RevokeKnowledge(Command):
    """Withdraw a knowledge revision."""

    kind: Literal["revoke_knowledge"] = "revoke_knowledge"
    item: KnowledgeRef
    reason: Text


class ProbeAdapter(Command):
    """Request a bounded capability probe."""

    kind: Literal["probe_adapter"] = "probe_adapter"
    adapter: AdapterRef
    expires_at: Instant


class ReleaseResult(Command):
    """Request delivery after verification."""

    kind: Literal["release_result"] = "release_result"
    task: TaskRef
    result: Ref
    validations: tuple[ValidationRef, ...]
