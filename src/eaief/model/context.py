"""Typed inputs and disclosures carried by immutable context packages."""

from typing import Literal

from pydantic import Field

from .base import Count, Instant, JsonObject, Text, Value
from .references import EvidenceRef, GapRef, GateRef, RequirementRef, SpecificationRef

Standing = Literal["final", "draft", "withdrawn", "superseded", "expired", "revoked"]
GateDecision = Literal[
    "ready", "conditional", "not_applicable", "blocked", "awaiting_input", "not_evaluated"
]


class ContextBudget(Value):
    """An explicit token ceiling. A null maximum explicitly requests unlimited context."""

    maximum: Count | None


class StrategyVersion(Value):
    """Identify a render format, strategy, or token counter and its configuration."""

    name: Text
    version: Text
    settings: JsonObject | None = None


class ContextGap(Value):
    """Keep the precise subjects and requirement of an outstanding evidence need."""

    gap: GapRef
    requirement: RequirementRef
    subjects: tuple[Text, ...]
    reason: Literal["missing", "unknown", "expired", "conflicting", "inaccessible", "unverified"]


class ContextCondition(Value):
    """Bind a disclosed condition to its originating requirement."""

    requirement: RequirementRef
    text: Text


class ContextOmission(Value):
    """Identify an excluded witness and the reason it did not enter the input."""

    evidence: EvidenceRef | None = None
    locator: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    visible: bool = Field(default=True, exclude_if=lambda value: value)
    reason: Literal["unavailable", "not_in_force", "classification", "budget", "duplicate", "blank"]


class ContextConflict(Value):
    """Keep all disclosed sides of one unresolved assessment together."""

    requirement: RequirementRef
    sides: tuple[EvidenceRef, ...]


class ContextItemState(Value):
    """Represent an item whose original text cannot be delivered, at its position only."""

    position: Count
    state: Literal["withheld", "erased"]


class GatePublication(Value):
    """Inputs and typed disclosures bound atomically to a stored gate report."""

    report: GateRef
    specification: SpecificationRef
    as_of: Instant
    known_at: Instant
    condition_details: tuple[ContextCondition, ...]
