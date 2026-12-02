"""Declared aggregate states and their legal adjacency. Authorization is a separate decision."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from eaief.kernel.errors import IllegalTransition


class TaskState(StrEnum):
    """States of the task aggregate."""

    RECEIVED = "received"
    SCOPED = "scoped"
    ENRICHING = "enriching"
    WAITING_HUMAN = "waiting_human"
    BLOCKED = "blocked"
    PLANNING = "planning"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    VALIDATING = "validating"
    RETRY_WAIT = "retry_wait"
    CANCEL_REQUESTED = "cancel_requested"
    RECONCILING = "reconciling"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ARCHIVED = "archived"


class ExecutionState(StrEnum):
    """States of the execution aggregate."""

    QUEUED = "queued"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    BUSINESS_COMPLETED = "business_completed"
    UNKNOWN_EFFECT = "unknown_effect"
    RECONCILING = "reconciling"
    EFFECT_MISMATCH = "effect_mismatch"
    MANUAL = "manual"
    COMPENSATING = "compensating"
    VERIFIED = "verified"
    COMPENSATED = "compensated"
    CANCELLED_BEFORE_SUBMIT = "cancelled_before_submit"
    FAILED_PRE_SUBMIT = "failed_pre_submit"


class KnowledgeState(StrEnum):
    """States of the knowledge aggregate."""

    RAW = "raw"
    CANDIDATE = "candidate"
    VERIFIED = "verified"
    ACCEPTED = "accepted"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    QUARANTINED = "quarantined"
    REJECTED = "rejected"
    REVOKED = "revoked"


class ApprovalState(StrEnum):
    """States of the approval aggregate."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVOKED = "revoked"
    EXPIRED = "expired"
    CONSUMED = "consumed"


class SourceState(StrEnum):
    """States of the source aggregate."""

    REGISTERED = "registered"
    VALIDATING = "validating"
    VALIDATED = "validated"
    ACTIVE = "active"
    DEGRADED = "degraded"
    SUSPENDED = "suspended"
    REVOKED = "revoked"


@dataclass(frozen=True, slots=True)
class StateMachine:
    """Initial state and immutable outgoing destinations, including empty terminal sets."""

    initial: str
    edges: Mapping[str, tuple[str, ...]]


MACHINES: Mapping[str, StateMachine] = MappingProxyType(
    {
        "task": StateMachine(
            "received",
            MappingProxyType(
                {
                    "received": ("scoped", "cancelled", "failed"),
                    "scoped": ("enriching", "blocked", "cancelled"),
                    "enriching": (
                        "waiting_human",
                        "blocked",
                        "planning",
                        "partial",
                        "retry_wait",
                        "cancelled",
                        "failed",
                    ),
                    "waiting_human": ("enriching", "cancelled", "blocked"),
                    "blocked": ("enriching", "partial", "cancelled", "failed"),
                    "planning": (
                        "enriching",
                        "awaiting_approval",
                        "executing",
                        "validating",
                        "blocked",
                        "cancelled",
                    ),
                    "awaiting_approval": ("executing", "enriching", "blocked", "cancelled"),
                    "executing": ("validating", "reconciling", "retry_wait", "cancel_requested"),
                    "validating": (
                        "enriching",
                        "completed",
                        "partial",
                        "failed",
                        "reconciling",
                        "blocked",
                    ),
                    "retry_wait": ("enriching", "reconciling", "cancelled"),
                    "cancel_requested": ("reconciling", "cancelled", "validating"),
                    "reconciling": ("validating", "blocked", "partial", "failed", "cancelled"),
                    "completed": ("archived",),
                    "partial": ("archived",),
                    "failed": ("archived",),
                    "cancelled": ("archived",),
                    "archived": (),
                }
            ),
        ),
        "execution": StateMachine(
            "queued",
            MappingProxyType(
                {
                    "queued": ("submitted", "cancelled_before_submit", "failed_pre_submit"),
                    "submitted": (
                        "accepted",
                        "unknown_effect",
                        "business_completed",
                        "effect_mismatch",
                    ),
                    "accepted": ("business_completed", "unknown_effect", "effect_mismatch"),
                    "business_completed": ("verified", "effect_mismatch", "unknown_effect"),
                    "unknown_effect": ("reconciling",),
                    "reconciling": (
                        "accepted",
                        "business_completed",
                        "verified",
                        "effect_mismatch",
                        "manual",
                    ),
                    "effect_mismatch": ("manual", "compensating"),
                    "manual": ("reconciling", "compensating"),
                    "compensating": ("compensated", "unknown_effect", "manual"),
                    "verified": (),
                    "compensated": (),
                    "cancelled_before_submit": (),
                    "failed_pre_submit": (),
                }
            ),
        ),
        "knowledge": StateMachine(
            "raw",
            MappingProxyType(
                {
                    "raw": ("candidate", "revoked", "quarantined"),
                    "candidate": ("verified", "rejected", "revoked", "quarantined"),
                    "verified": ("accepted", "rejected", "revoked", "quarantined"),
                    "accepted": ("active", "revoked", "quarantined"),
                    "active": ("superseded", "revoked", "quarantined"),
                    "superseded": ("revoked",),
                    "quarantined": ("revoked", "rejected"),
                    "rejected": (),
                    "revoked": (),
                }
            ),
        ),
        "conflict": StateMachine(
            "open", MappingProxyType({"open": ("resolved",), "resolved": ("open",)})
        ),
        "approval": StateMachine(
            "pending",
            MappingProxyType(
                {
                    "pending": ("approved", "rejected", "revoked", "expired"),
                    "approved": ("consumed", "revoked", "expired"),
                    "rejected": (),
                    "revoked": (),
                    "expired": (),
                    "consumed": (),
                }
            ),
        ),
        "source": StateMachine(
            "registered",
            MappingProxyType(
                {
                    "registered": ("validating", "validated", "revoked"),
                    "validating": ("validated", "suspended", "revoked"),
                    "validated": ("active", "suspended", "revoked"),
                    "active": ("degraded", "suspended", "revoked"),
                    "degraded": ("active", "suspended", "revoked"),
                    "suspended": ("validating", "revoked"),
                    "revoked": (),
                }
            ),
        ),
    }
)


def transition(aggregate: str, current: str, requested: str) -> str:
    """Return a declared destination or raise IllegalTransition for any unknown edge."""
    machine = MACHINES.get(aggregate)
    if machine is None or requested not in machine.edges.get(current, ()):
        raise IllegalTransition("The requested aggregate state change is not declared.")
    return requested
