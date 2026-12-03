"""Reference checks reusable against installed or out-of-tree ranking plugins."""

from collections import Counter
from math import isfinite
from struct import error, pack
from typing import TypeVar

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.model import AdapterManifest, IndexEntry, IndexHit, SearchQuery
from eaief.ports import Embedder, Reranker

RankValue = TypeVar("RankValue", IndexEntry, IndexHit, SearchQuery)


def with_fields(value: RankValue, **fields: object) -> RankValue:
    """Construct a newly validated ranking value, preserving nested typed references."""
    data = {name: getattr(value, name) for name in type(value).model_fields}
    return type(value).model_validate(data | fields)


def embedding_space(manifest: AdapterManifest) -> tuple[str, int]:
    if manifest.port != "Embedder" or manifest.dimension is None or manifest.dimension > 16000:
        raise InvalidValue("The embedder must describe its identity and supported dimension.")
    return f"{manifest.name}@{manifest.version}", manifest.dimension


def vector_bytes(values: tuple[float, ...], dimension: int) -> bytes:
    if (
        len(values) != dimension
        or not 1 <= dimension <= 16000
        or not all(isfinite(x) for x in values)
    ):
        raise InvalidValue("Embedding coordinates must be finite and match the declared dimension.")
    try:
        return pack(f"<{dimension}f", *values)
    except (OverflowError, error):
        raise InvalidValue("Embedding coordinates must fit in float32.") from None


async def embed_batch(
    adapter: Embedder, ctx: RequestContext, texts: tuple[str, ...], dimension: int
) -> tuple[tuple[float, ...], ...]:
    rows = await adapter.embed(ctx, texts)
    if len(rows) != len(texts):
        raise InvalidValue("The embedder changed the batch length.")
    for row in rows:
        vector_bytes(row, dimension)
    return rows


async def checked_rerank(
    adapter: Reranker, ctx: RequestContext, query: SearchQuery, hits: tuple[IndexHit, ...]
) -> tuple[IndexHit, ...]:
    ordered = await adapter.rerank(ctx, query, hits)
    if Counter(h.model_dump_json() for h in ordered) != Counter(h.model_dump_json() for h in hits):
        raise InvalidValue("A reranker may only reorder the supplied hits.")
    return ordered
