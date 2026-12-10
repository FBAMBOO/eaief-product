"""Typed claims, UTF-8 answer spans and provenance shared by verification results."""

from hashlib import sha256
from typing import Literal, Self

from pydantic import Field, JsonValue, TypeAdapter, ValidationError, model_validator

from eaief.kernel.errors import InvalidValue

from .base import Count, Digest, Positive, Text, Value
from .context import StrategyVersion
from .references import ClaimAssessmentRef, ClaimRef, EvidenceRef

Outcome = Literal["supported", "unsupported", "contradicted", "not_verifiable"]
Disposition = Literal["released", "qualified", "withheld", "escalated"]
_TEXT = TypeAdapter[str](Text)


def blank_output(value: str) -> bool:
    """Decide membership using the very same constraint as published nonblank answers."""
    try:
        _TEXT.validate_python(value, strict=True)
    except ValidationError:
        return True
    return False


class AnswerSpan(Value):
    """A half-open byte interval within the original UTF-8 response."""

    start: Count
    end: Count

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end < self.start:
            raise InvalidValue("An answer span must end at or after its start.")
        return self


class CitedValue(Value):
    evidence: EvidenceRef
    pointer: str


class Proposition(Value):
    kind: Literal["record", "abstention", "numeric", "entailment", "opaque"]
    value: JsonValue
    operation: Text | None = None
    operands: tuple[CitedValue, ...] = ()
    unit: Text | None = None


class CheckReason(Value):
    check: Literal[
        "identity", "authority", "status", "support", "conflict", "citation", "execution", "policy"
    ]
    code: Text


class VerifierResult(Value):
    """A configured verifier's applicability and its contribution to specific support."""

    verifier: StrategyVersion
    applies: bool
    outcome: Outcome | None
    reasons: tuple[CheckReason, ...]

    @model_validator(mode="after")
    def _ran(self) -> Self:
        if self.applies != (self.outcome is not None):
            raise InvalidValue("An applicable verifier requires a recorded outcome.")
        return self


class ClaimPresence(Value):
    assessment: ClaimAssessmentRef
    claim: ClaimRef
    present: bool


class AbsentClaim(ClaimPresence):
    present: Literal[False]


class DeliveryEdit(Value):
    claim: ClaimRef
    raw_span: AnswerSpan
    inserted_at: Count
    inserted: str


class BlankAnswer(Value):
    """Keep the exact raw string and check both measurements against its UTF-8 bytes."""

    raw_answer: str = Field(json_schema_extra={"not": _TEXT.json_schema()})
    byte_count: Count
    raw_digest: Digest

    @model_validator(mode="after")
    def _bytes(self) -> Self:
        if not blank_output(self.raw_answer):
            raise InvalidValue("Only a blank observation may use this answer form.")
        data = self.raw_answer.encode()
        if self.byte_count != len(data) or self.raw_digest != "sha256:" + sha256(data).hexdigest():
            raise InvalidValue("The raw answer and its byte measurements disagree.")
        return self


class RecordFormat(Value):
    """Data selectors address the original record and its governed authority/validity envelope."""

    name: Text
    version: Text
    type_id: Text
    type_version: Text
    type_revision: Positive
    subjects: str
    predicate: str
    conclusion: str
    status: str
    authority: str
    validity: str
    ordered: bool
