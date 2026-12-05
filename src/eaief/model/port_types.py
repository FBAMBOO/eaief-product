"""Wire values used where an adapter operation needs more than an existing domain revision."""

import base64
from typing import Literal, Self

from pydantic import Field, model_validator

from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref

from .base import Count, Digest, Instant, JsonObject, Positive, Text, Value
from .governance import Capability
from .information import Classification
from .references import ContextRef, ObservationRef, SnapshotRef, SourceRef
from .tasks import Predicate


class Health(Value):
    """Observed availability and an optional diagnostic suitable for callers."""

    status: Literal["healthy", "degraded", "unavailable", "unknown"]
    detail: Text | None = None


RefusalReason = Literal[
    "oversized",
    "unreadable",
    "changed",
    "multiple_links",
    "undecodable",
    "invalid_record",
    "invalid_locator",
    "duplicate_locator",
    "authority_assignment",
    "invalid_identity",
]


class RecordRefusal(Value):
    """A record-local capture outcome. A missing digest means the bytes were not obtained."""

    reason: RefusalReason
    observed_size: Count | None = None
    content_digest: Digest | None = None


class SourceRecord(Value):
    """A located observation from a source snapshot before ingestion."""

    locator: Text
    snapshot: SnapshotRef
    media_type: Text
    content: str
    acl: tuple[Text, ...]
    content_encoding: Literal["utf-8", "base64"] = "utf-8"

    # Older connectors bind both identities through the pinned snapshot.
    tenant: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    source: SourceRef | None = Field(default=None, exclude_if=lambda value: value is None)
    classification: Classification | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    refusal: RecordRefusal | None = Field(default=None, exclude_if=lambda value: value is None)

    @classmethod
    def from_bytes(
        cls,
        *,
        locator: str,
        snapshot: SnapshotRef,
        media_type: str,
        raw: bytes,
        acl: tuple[str, ...],
    ) -> Self:
        """Represent arbitrary retrieved octets without converting the document's encoding."""
        return cls(
            locator=locator,
            snapshot=snapshot,
            media_type=media_type,
            acl=acl,
            content=base64.b64encode(raw).decode("ascii"),
            content_encoding="base64",
        )

    def raw_bytes(self, maximum: int) -> bytes:
        """Recover the exact bytes within a size limit or raise a redacted kernel problem."""
        if self.refusal is not None:
            raise InvalidValue("The snapshot record was refused: " + self.refusal.reason + ".")
        if maximum < 0:
            raise InvalidValue("Choose a nonnegative byte limit.")
        try:
            if self.content_encoding == "base64":
                if len(self.content) > 4 * ((maximum + 2) // 3):
                    raise InvalidValue("Document exceeds the raw byte limit.")
                data = base64.b64decode(self.content, validate=True)
                if base64.b64encode(data).decode("ascii") != self.content:
                    raise InvalidValue("Noncanonical base64 source content.")
            else:
                if len(self.content) > maximum:
                    raise InvalidValue("Document exceeds the raw byte limit.")
                data = self.content.encode("utf-8")
        except (UnicodeError, ValueError):
            raise InvalidValue("Invalid source content encoding.") from None
        if len(data) > maximum:
            raise InvalidValue("Document exceeds the raw byte limit.")
        return data


class SourcePage(Value):
    """A bounded page of source records with an optional continuation position."""

    records: tuple[SourceRecord, ...]
    next_cursor: Text | None = None


class SearchQuery(Value):
    """A scoped lexical, vector or structured query with a result limit."""

    text: str
    vector: tuple[float, ...] = ()
    filters: tuple[Predicate, ...] = ()
    limit: Positive
    as_of: Instant | None = Field(default=None, exclude_if=lambda value: value is None)
    history: bool = Field(default=False, exclude_if=lambda value: not value)

    method: Literal["lexical", "vector", "fused"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    embedder: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    dimension: Positive | None = Field(default=None, exclude_if=lambda v: v is None)
    sources: tuple[SourceRef, ...] = Field(default=(), exclude_if=lambda v: not v)


class IndexEntry(Value):
    """A tenant-scoped governed projection for indexing."""

    revision_ref: Ref
    text: str
    acl: tuple[Text, ...]
    vector: tuple[float, ...] = ()
    locator: Text | None = Field(default=None, exclude_if=lambda value: value is None)

    embedder: Text | None = Field(default=None, exclude_if=lambda v: v is None)
    dimension: Positive | None = Field(default=None, exclude_if=lambda v: v is None)


class IndexHit(Value):
    """Refer to an indexed revision at the returned score."""

    revision_ref: Ref
    score: float
    locator: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    standing: tuple[Literal["superseded", "revoked", "expired"], ...] = Field(
        default=(), exclude_if=lambda value: not value
    )

    source: SourceRef | None = Field(default=None, exclude_if=lambda v: v is None)
    method: Literal["lexical", "vector", "fused"] = Field(
        default="lexical", exclude_if=lambda v: v == "lexical"
    )
    method_scores: tuple[tuple[Literal["lexical", "vector"], float], ...] = Field(
        default=(), exclude_if=lambda v: not v
    )


class TextSegment(Value):
    """Untrusted source text and its reference within the original record."""

    locator: Text
    text: str
    trust: Literal["untrusted"] = "untrusted"


class ModelMessage(Value):
    """A message with its role and exact textual content."""

    role: Literal["user", "assistant", "system", "tool"]
    content: str


class ModelRequest(Value):
    """Input to completion, including optional tools, output schema and streaming mode."""

    model: Text
    messages: tuple[ModelMessage, ...]
    tools: tuple[Capability, ...] = ()
    output_schema: JsonObject | None = None
    stream: bool = False
    classification: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    context: ContextRef | None = Field(default=None, exclude_if=lambda value: value is None)


class ModelChunk(Value):
    """A completion fragment or the final completion, with ordered sequence and tool calls."""

    request_id: Text
    sequence: Count
    text: str
    tool_calls: tuple[JsonObject, ...] = ()
    final: bool
    observation: ObservationRef | None = Field(default=None, exclude_if=lambda value: value is None)
    trust: Literal["untrusted"] | None = Field(default=None, exclude_if=lambda value: value is None)
    validation: Literal["unvalidated", "validated"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def _verdict(self) -> Self:
        if self.validation is not None and (self.validation == "validated") != self.final:
            raise InvalidValue("Only a final model chunk can carry the validated verdict.")
        return self


class PolicyRequest(Value):
    """The intended action, resource and attributes to evaluate for the caller."""

    action: Text
    resource: Ref
    attributes: JsonObject


class WorkflowSignal(Value):
    """A named, idempotent signal for a workflow run."""

    name: Text
    idempotency_key: Text
    arguments: JsonObject


class Lease(Value):
    """A time-bounded right to act with a monotonically increasing fencing token."""

    resource: Ref
    holder: Text
    fence: Positive
    expires_at: Instant


class IdempotencyEntry(Value):
    """A request fingerprint and the resulting revision for an idempotent operation."""

    key: Text
    fingerprint: Digest
    result: Ref


class TelemetryPoint(Value):
    """A timestamped observation with attributes and an optional numeric measurement."""

    name: Text
    time: Instant
    attributes: JsonObject
    value: float | None = None
