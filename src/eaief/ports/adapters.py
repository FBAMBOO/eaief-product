"""Async adapter surfaces for sources, parsing, retrieval, reasoning, actions and governance."""

from collections.abc import AsyncIterable, AsyncIterator
from typing import Protocol

from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model.base import JsonObject
from eaief.model.events import Event
from eaief.model.governance import (
    ActionIntent,
    AdapterManifest,
    Capability,
    Claim,
    ClaimAssessment,
    Execution,
    PolicyDecision,
    Receipt,
)
from eaief.model.information import ChangeCursor, Evidence, Snapshot, SourceCapabilities, Tombstone
from eaief.model.port_types import (
    Health,
    IndexEntry,
    IndexHit,
    Lease,
    ModelChunk,
    ModelRequest,
    PolicyRequest,
    SearchQuery,
    SourcePage,
    SourceRecord,
    TelemetryPoint,
    TextSegment,
    WorkflowSignal,
)
from eaief.model.tasks import ContextPackage, Operation, Task, TokenUsage


class SourceConnector(Protocol):
    """Read and invalidate governed observations from a registered source."""

    async def describe(self, context: RequestContext) -> AdapterManifest:
        """Return connector identity or fail if configuration is invalid."""
        ...

    async def capabilities(self, context: RequestContext) -> SourceCapabilities:
        """Describe supported reads and consistency, or fail if unavailable."""
        ...

    async def probe(self, context: RequestContext) -> Health:
        """Check connectivity and permissions, reporting degraded or unavailable access."""
        ...

    async def snapshot(self, context: RequestContext) -> Snapshot:
        """Pin a source view or report the unsupported consistency guarantee."""
        ...

    async def discover(
        self, context: RequestContext, snapshot: Ref, cursor: str | None, limit: int
    ) -> SourcePage:
        """List bounded records in a snapshot or fail on an expired cursor."""
        ...

    async def fetch(self, context: RequestContext, snapshot: Ref, locator: str) -> SourceRecord:
        """Read the located record or fail on denial, deletion or a stale snapshot."""
        ...

    async def search(
        self, context: RequestContext, snapshot: Ref, query: SearchQuery
    ) -> SourcePage:
        """Return visible matches or fail if the query method is unsupported."""
        ...

    async def change_feed(
        self, context: RequestContext, cursor: ChangeCursor, limit: int
    ) -> SourcePage:
        """Read a bounded change page or fail if its cursor is stale."""
        ...

    async def tombstones(
        self, context: RequestContext, cursor: ChangeCursor, limit: int
    ) -> tuple[Tombstone, ...]:
        """Return visible deletions or fail if the cursor is stale."""
        ...

    async def verify_acl(self, context: RequestContext, locator: str) -> bool:
        """Return current permission, or raise if access cannot be verified."""
        ...

    async def health(self, context: RequestContext) -> Health:
        """Report observed health, using unknown when the source cannot be observed."""
        ...

    async def revoke(self, context: RequestContext, source: Ref) -> None:
        """Invalidate access to the source or raise if revocation cannot be confirmed."""
        ...

    async def close(self, context: RequestContext) -> None:
        """Release connector resources or raise a kernel problem on failure."""
        ...


class Parser(Protocol):
    """Parse source content into citable text."""

    async def supports(self, context: RequestContext, media_type: str) -> bool:
        """Return whether the media type is supported, or fail on an invalid declaration."""
        ...

    async def parse(self, context: RequestContext, record: SourceRecord) -> tuple[TextSegment, ...]:
        """Return located segments or fail on malformed or unsupported input."""
        ...


class Index(Protocol):
    """Maintain a governed revision projection and query it within caller scope."""

    async def upsert(self, context: RequestContext, entries: tuple[IndexEntry, ...]) -> None:
        """Index revisions or fail if the projection cannot be updated."""
        ...

    async def delete(self, context: RequestContext, revisions: tuple[Ref, ...]) -> None:
        """Purge revisions or fail if invalidation cannot be confirmed."""
        ...

    async def query(self, context: RequestContext, query: SearchQuery) -> tuple[IndexHit, ...]:
        """Return visible ranked hits or fail for an unsupported filter."""
        ...

    async def rebuild(self, context: RequestContext, entries: AsyncIterable[IndexEntry]) -> None:
        """Replace the projection from visible entries or fail without publishing a partial index."""
        ...


class Embedder(Protocol):
    """Produce ordered vectors for a batch of inputs."""

    async def describe(self, context: RequestContext) -> AdapterManifest:
        """Describe provider capabilities or fail if unavailable."""
        ...

    async def embed(
        self, context: RequestContext, texts: tuple[str, ...]
    ) -> tuple[tuple[float, ...], ...]:
        """Return one vector per input in order or raise a provider problem."""
        ...


class ModelProvider(Protocol):
    """Count input tokens and obtain typed or streaming model output."""

    async def capabilities(self, context: RequestContext) -> AdapterManifest:
        """Describe supported modes, or raise a provider problem."""
        ...

    async def count_tokens(self, context: RequestContext, request: ModelRequest) -> TokenUsage:
        """Report token count and basis or explicitly return an unknown count."""
        ...

    async def complete(
        self, context: RequestContext, request: ModelRequest
    ) -> ModelChunk | AsyncIterator[ModelChunk]:
        """Return a final chunk or an ordered stream, or fail for unsupported features."""
        ...

    async def cancel(self, context: RequestContext, request_id: str) -> None:
        """Cancel the named request or raise if cancellation cannot be confirmed."""
        ...


class Reranker(Protocol):
    """Rerank an already access-filtered collection."""

    async def rerank(
        self, context: RequestContext, query: SearchQuery, hits: tuple[IndexHit, ...]
    ) -> tuple[IndexHit, ...]:
        """Reorder the given candidates or raise if scoring fails."""
        ...


class PolicyEngine(Protocol):
    """Evaluate policy decisions for caller-scoped actions."""

    async def decide(self, context: RequestContext, request: PolicyRequest) -> PolicyDecision:
        """Return an explicit effect and obligations, or fail closed on evaluation errors."""
        ...

    async def explain(self, context: RequestContext, decision: PolicyDecision) -> tuple[str, ...]:
        """Explain matched rules or fail for an unavailable decision."""
        ...

    async def load(self, context: RequestContext, policy: JsonObject) -> None:
        """Install a policy or raise while retaining the last valid rule set."""
        ...


class Tool(Protocol):
    """Submit and reconcile explicit, governed action intents."""

    async def describe(self, context: RequestContext) -> Capability:
        """Describe effect class and idempotency, or raise a configuration problem."""
        ...

    async def submit(self, context: RequestContext, intent: ActionIntent, fence: int) -> Execution:
        """Submit a fenced intent or report an uncertain effect on ambiguous completion."""
        ...

    async def status(self, context: RequestContext, execution: Ref) -> Execution:
        """Read attempt status or fail if unobservable."""
        ...

    async def readback(self, context: RequestContext, execution: Ref) -> Receipt:
        """Return observed effect evidence or raise when no effect can be confirmed."""
        ...

    async def cancel(self, context: RequestContext, execution: Ref) -> Execution:
        """Request cancellation or raise if the attempt cannot be cancelled."""
        ...

    async def compensate(
        self, context: RequestContext, execution: Ref, intent: ActionIntent
    ) -> Execution:
        """Submit an explicit compensating intent or raise for an unsupported compensation."""
        ...


class WorkflowEngine(Protocol):
    """Drive checkpointed runs with explicit signals and cancellation."""

    async def start(self, context: RequestContext, task: Task, idempotency_key: str) -> Operation:
        """Start a task run or fail on a conflicting idempotency key."""
        ...

    async def signal(self, context: RequestContext, run: Ref, signal: WorkflowSignal) -> None:
        """Deliver an idempotent signal or fail for a closed run."""
        ...

    async def query(self, context: RequestContext, run: Ref) -> Operation:
        """Read the visible run state or raise if unavailable."""
        ...

    async def cancel(self, context: RequestContext, run: Ref, reason: str) -> Operation:
        """Request cancellation or raise if the run is already terminal."""
        ...

    async def resume(self, context: RequestContext, run: Ref, lease: Lease) -> Operation:
        """Resume a checkpoint or fail on stale ownership."""
        ...


class ClaimVerifier(Protocol):
    """Extract claims and test their specific conclusions against evidence."""

    async def extract(
        self, context: RequestContext, answer: str, package: ContextPackage
    ) -> tuple[Claim, ...]:
        """Extract claims with identifiers and citations or raise if parsing fails."""
        ...

    async def assess(
        self, context: RequestContext, claim: Claim, evidence: tuple[Evidence, ...]
    ) -> ClaimAssessment:
        """Return a witnessed outcome, including not_verifiable for unsupported reasoning."""
        ...


class EventSink(Protocol):
    """Accept at-least-once event publication."""

    async def publish(self, context: RequestContext, event: Event) -> None:
        """Acknowledge a catalogued event or raise so the outbox can retry."""
        ...


class Telemetry(Protocol):
    """Export spans, measurements and diagnostic records."""

    async def span(self, context: RequestContext, point: TelemetryPoint) -> None:
        """Record a span observation or raise on exporter failure."""
        ...

    async def metric(self, context: RequestContext, point: TelemetryPoint) -> None:
        """Record a measurement or raise on exporter failure."""
        ...

    async def log(self, context: RequestContext | None, point: TelemetryPoint) -> None:
        """Record a diagnostic. Context-free signals pass None to protect caller data."""
        ...


class Tokenizer(Protocol):
    """Measure and bound model input using an explicit counting basis."""

    async def count(self, context: RequestContext, text: str) -> TokenUsage:
        """Return a count with its basis or an explicit unknown measurement."""
        ...

    async def truncate(self, context: RequestContext, text: str, maximum: int) -> str:
        """Return text within the given limit or fail if the limit cannot be established."""
        ...
