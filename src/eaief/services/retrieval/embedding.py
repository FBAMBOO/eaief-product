"""Resolve stored embedding inputs against the current object head and the caller's read access."""

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, MissingRecord
from eaief.model import EmbeddingSegment, InformationObject
from eaief.model.object_access import Audience, readable
from eaief.model.payloads import SOURCE_DOCUMENT
from eaief.ports import SecurityUnit
from eaief.ports.embedding import SegmentContent
from eaief.ports.source_storage import SourceData, source_data
from eaief.ports.storage import Repository, UnitOfWork
from eaief.services.catalog.witnesses import audience
from eaief.services.sources.objects import object_head, withdrawn


async def _content(
    repo: Repository[InformationObject], sources: SourceData, view: Audience, part: EmbeddingSegment
) -> SegmentContent | None:
    obj = await repo.get(part.object_ref)
    if obj.payload.type_id != SOURCE_DOCUMENT or not readable(view, obj):
        return None
    head = await object_head(sources, obj.provenance.source, obj.provenance.locator)
    if head is None or head.object_ref.id != obj.id or head.deleted or head.withheld:
        return None
    # An earlier revision is read by the rule fetch applies (239.3, 245.4.1).
    if head.object_ref != part.object_ref and withdrawn(
        await repo.history(obj.id), part.object_ref.revision, head.erased
    ):
        return None
    current = obj if head.object_ref == part.object_ref else await repo.get(head.object_ref)
    if not readable(view, current):
        return None
    levels = view.lattice.lower
    if current.classification in levels[obj.classification]:
        level = obj.classification
    elif obj.classification in levels[current.classification]:
        level = current.classification
    else:
        return None
    items = obj.payload.content.unpack().get("segments")
    if not isinstance(items, list):
        return None
    matches = [
        s.get("text") for s in items if isinstance(s, dict) and s.get("locator") == part.locator
    ]
    if len(matches) != 1 or not isinstance(matches[0], str):
        return None
    return SegmentContent(matches[0], level)


async def read_embedding_segments(
    unit: UnitOfWork, context: RequestContext, segments: tuple[EmbeddingSegment, ...]
) -> tuple[SegmentContent | None, ...]:
    """Read exact locators. A missing, withdrawn or unreadable revision supplies no content."""
    if not isinstance(unit, SecurityUnit):
        raise ConfigurationError("A governed segment reader requires a security unit.")
    view = await audience(unit, context)
    repo = await unit.repository(InformationObject)
    sources = await source_data(unit)
    result: list[SegmentContent | None] = []
    for part in segments:
        try:
            result.append(await _content(repo, sources, view, part))
        except MissingRecord:
            result.append(None)
    return tuple(result)
