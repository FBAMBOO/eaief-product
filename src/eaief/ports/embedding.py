"""Content and provenance supplied by a tenant-bound embedding input reader."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model import EmbeddingSegment
from eaief.ports.storage import UnitOfWork


@dataclass(frozen=True, slots=True)
class SegmentContent:
    text: str = field(repr=False)
    classification: str


SegmentReader = Callable[
    [UnitOfWork, RequestContext, tuple[EmbeddingSegment, ...]],
    Awaitable[tuple[SegmentContent | None, ...]],
]
QueryClassification = Callable[[RequestContext, str], str | None]


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    """An absent vector is an unavailable method. The reference identifies its governed call."""

    vector: tuple[float, ...] | None = field(repr=False)
    observation: Ref | None

    @property
    def status(self) -> str:
        return "unavailable" if self.vector is None else "available"


@runtime_checkable
class ReferencedEmbedder(Protocol):
    """Keep stored segment addresses and an optional query plan across the embedding boundary."""

    async def embed_segments(
        self, context: RequestContext, segments: tuple[EmbeddingSegment, ...]
    ) -> tuple[EmbeddingResult, ...]: ...

    async def embed_query(
        self,
        context: RequestContext,
        text: str,
        *,
        classification: str | None = None,
        plan: Ref | None = None,
    ) -> EmbeddingResult: ...
