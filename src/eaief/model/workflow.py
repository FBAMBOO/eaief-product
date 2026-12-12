"""Durable workflow records. Checkpoints address content through its immutable revision."""

from typing import Literal

from eaief.kernel.context import ControlMode
from eaief.kernel.refs import Ref

from .base import Count, Digest, Instant, Positive, Revision, Text
from .commands import Command
from .references import (
    AdapterRef,
    CommandRef,
    DeliveryRef,
    HumanStepRef,
    ModeDecisionRef,
    OperationRef,
    PolicyRef,
    TaskRef,
    WorkflowRunRef,
)


class WorkflowRun(Revision):
    """Anchor a cursor and its current operation to one task and requester."""

    prefix = "wfr"
    task: TaskRef
    principal: Text
    trace_id: Text
    pipeline_digest: Digest
    deadline: Instant
    cursor: Count
    operation: OperationRef
    waiting: Ref | None = None
    timer: Ref | None = None
    attempt: Positive = 1


class StageCheckpoint(Revision):
    """Address one committed attempt and its ordered input, output and event evidence."""

    prefix = "wcp"
    run: WorkflowRunRef
    stage: Text
    iteration: Count
    attempt: Positive
    sequence: Positive
    fence: Positive
    inputs: tuple[tuple[Ref, Digest], ...]
    outputs: tuple[tuple[Ref, Digest], ...]
    events: tuple[Ref, ...]
    outcome: Literal["advanced", "waiting", "retry", "completed", "failed", "cancelled"]
    next_stage: Text | None = None


class WorkflowTimer(Revision):
    """A clock deadline bound to one generation of a waiting step."""

    prefix = "tmr"
    run: WorkflowRunRef
    target: Ref
    due: Instant
    generation: Positive
    kind: Literal["retry", "human", "deadline", "wake"]
    state: Literal["pending", "fired", "cancelled"]


class SignalReceipt(Revision):
    """Record the immutable result of one authenticated signal."""

    prefix = "wsg"
    run: WorkflowRunRef
    step: Ref
    name: Text
    key: Text
    fingerprint: Digest
    result: Ref


class HumanStep(Revision):
    """A time-limited request for an authorized person to act."""

    prefix = "hst"
    task: TaskRef
    run: WorkflowRunRef
    stage: Text
    kind: Literal["clarification", "approval", "review"]
    target: Ref
    asked_digest: Digest
    eligibility: PolicyRef
    expires_at: Instant
    on_expiry: Literal["block", "replan", "withhold"]
    state: Literal["open", "answered", "expired", "cancelled"]
    answer: Ref | None = None


class RunTask(Command):
    """Advance a task to its next suspension or terminal state."""

    kind: Literal["run_task"] = "run_task"
    task: TaskRef


class DecideReview(Command):
    """Decide on exactly the escalated delivery the reviewer read."""

    kind: Literal["decide_review"] = "decide_review"
    task: TaskRef
    step: HumanStepRef
    delivery: DeliveryRef
    delivery_digest: Digest
    decision: Literal["release", "withhold"]
    reason: Text


class ReviewDecision(Revision):
    """Keep the review separate from the gate's assessment."""

    prefix = "rvd"
    command: CommandRef
    step: HumanStepRef
    delivery: DeliveryRef
    delivery_digest: Digest
    decision: Literal["release", "withhold"]
    reason: Text
    policy: PolicyRef


class ModeDecision(Revision):
    """Record one mode comparison and link to the preceding decision for this task."""

    prefix = "deg"
    task: TaskRef
    requested: ControlMode
    minimum: ControlMode
    declared: tuple[ControlMode, ...]
    effective: ControlMode | None
    stage: Text
    reason: Literal["requested", "degraded", "below_minimum", "unsupported"]
    manifest: AdapterRef
    previous: ModeDecisionRef | None = None
