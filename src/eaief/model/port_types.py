"""Wire values used where an adapter operation needs more than an existing domain revision."""

from typing import Literal

from eaief.kernel.refs import Ref

from .base import Count, Digest, Instant, JsonObject, Positive, Text, Value
from .governance import Capability
from .references import SnapshotRef
from .tasks import Predicate


class Health(Value):
    """Observed availability and an optional diagnostic suitable for callers."""

    status: Literal["healthy", "degraded", "unavailable", "unknown"]
    detail: Text | None = None


class SourceRecord(Value):
    """A located observation from a source snapshot before ingestion."""

    locator: Text
    snapshot: SnapshotRef
    media_type: Text
    content: str
    acl: tuple[Text, ...]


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


class IndexEntry(Value):
    """A tenant-scoped governed projection for indexing."""

    revision_ref: Ref
    text: str
    acl: tuple[Text, ...]
    vector: tuple[float, ...] = ()


class IndexHit(Value):
    """Refer to an indexed revision at the returned score."""

    revision_ref: Ref
    score: float


class TextSegment(Value):
    """Parsed text and the locator used to cite it."""

    locator: Text
    text: str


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


class ModelChunk(Value):
    """A completion fragment or the final completion, with ordered sequence and tool calls."""

    request_id: Text
    sequence: Count
    text: str
    tool_calls: tuple[JsonObject, ...] = ()
    final: bool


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
