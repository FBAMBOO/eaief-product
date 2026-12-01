"""Task intake, requirements, retrieval plans and immutable model inputs."""

from typing import Literal, Self

from pydantic import model_validator

from eaief.kernel.context import ControlMode
from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref

from .base import Count, Digest, Instant, Positive, Revision, Score, Text, Value
from .information import AuthorityScope, Classification, LifecycleStatus
from .state_machines import TaskState


class OriginalPrompt(Revision):
    """Preserve the prompt as received, including its original whitespace."""

    prefix = "prm"
    text: Text


class RequestEnvelope(Revision):
    """Bind a prompt to the principal, purpose and requested control mode."""

    prefix = "req"
    prompt: Ref
    principal: Text
    purpose: Text
    control_mode: ControlMode
    trace_id: Text


class TaskSpecification(Revision):
    """Define the task objective, subjects, constraints and acceptance criteria."""

    prefix = "spc"
    task_type: Text
    objective: Text
    subjects: tuple[Text, ...]
    constraints: tuple[Text, ...]
    criteria: tuple[Text, ...]


class Task(Revision):
    """Track an intake envelope and specification through the task state machine."""

    prefix = "tsk"
    request: Ref
    specification: Ref
    state: TaskState


class Operation(Revision):
    """Track the asynchronous outcome of a command."""

    prefix = "opr"
    command: Ref
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    result: Ref | None = None
    problem_code: Text | None = None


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


class Requirement(Revision):
    """Describe one evidence need. A conditional requirement needs a predicate."""

    prefix = "rqt"
    description: Text
    priority: Literal["required", "conditional", "optional"]
    predicate: Predicate | None = None
    evidence_rule: EvidenceRule

    @model_validator(mode="after")
    def _conditional(self) -> Self:
        if (self.priority == "conditional") != (self.predicate is not None):
            raise InvalidValue("Only a conditional requirement takes a mandatory predicate.")
        return self


class RequirementProfile(Revision):
    """Version the requirements associated with a task type."""

    prefix = "prf"
    task_type: Text
    requirements: tuple[Ref, ...]
    lifecycle_status: LifecycleStatus


class Gap(Revision):
    """Explain a task's unmet requirement."""

    prefix = "gap"
    task: Ref
    requirement: Ref
    reason: Literal["missing", "unknown", "expired", "conflicting", "inaccessible", "unverified"]
    detail: Text


class SufficiencyReport(Revision):
    """Record a sufficiency assessment, evidence, gaps and disclosure conditions."""

    prefix = "suf"
    task: Ref
    profile: Ref
    decision: Literal[
        "ready", "conditional", "blocked", "awaiting_input", "not_applicable", "not_evaluated"
    ]
    gaps: tuple[Ref, ...]
    evidence: tuple[Ref, ...]
    conditions: tuple[Text, ...]


class RetrievalPlan(Revision):
    """Bound an evidence search by method, source, budget, filters and stop conditions."""

    prefix = "rtp"
    task: Ref
    sources: tuple[Ref, ...]
    methods: tuple[Literal["live", "lexical", "vector", "catalogue", "relation"], ...]
    query: Text
    filters: tuple[Predicate, ...]
    budget: Ref
    stop_conditions: tuple[Text, ...]


class RetrievalResult(Revision):
    """Explain a hit or refusal from one source at a specific revision."""

    prefix = "rtr"
    plan: Ref
    source: Ref
    access_decision: Ref
    outcome: Literal["found", "empty", "inaccessible", "unavailable"]
    evidence: tuple[Ref, ...]
    score: Score | None = None


class ContextItem(Value):
    """Ordered, citable item with pinning, trust and compression information."""

    evidence: Ref
    citation: Text
    text: Text
    pinned: bool
    untrusted: bool
    classification: Classification
    compression: tuple[Text, ...] = ()


class TokenUsage(Value):
    """Token count with an explicit measurement basis, or an unknown count."""

    basis: Literal["actual", "estimated", "unknown"]
    count: Count | None

    @model_validator(mode="after")
    def _measurement(self) -> Self:
        if (self.count is None) != (self.basis == "unknown"):
            raise InvalidValue("The token count must agree with its measurement basis.")
        return self


class ContextPackage(Revision):
    """Freeze the ordered items, token accounting and egress decision for a model input."""

    prefix = "ctx"
    task: Ref
    items: tuple[ContextItem, ...]
    tokens: TokenUsage
    classification: Classification
    egress_decision: Ref


class ContextDiff(Revision):
    """Identify how a context revision differs from its predecessor."""

    prefix = "dif"
    previous: Ref
    current: Ref
    additions: tuple[Ref, ...]
    retentions: tuple[Ref, ...]
    removals: tuple[Ref, ...]
    replacements: tuple[tuple[Ref, Ref], ...]
    invalidations: tuple[Ref, ...]


class ModelInputRecord(Revision):
    """Record the actual input when observable and name unobservable components."""

    prefix = "inp"
    context: Ref
    observed_at: Instant
    observed_input: str | None
    input_digest: Digest | None
    unobservable: tuple[Text, ...]
