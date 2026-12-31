"""Check retrieval citations against their stored source revision and current object head."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

from pydantic import TypeAdapter, ValidationError

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import ContextItem, EmbeddingSegment, InformationObject, JsonObject, Source
from eaief.model.context import Standing as ContextStanding
from eaief.model.information import Classification, LifecycleStatus
from eaief.model.object_access import Audience, readable
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import catalogue_data
from eaief.ports.source_storage import source_data
from eaief.services.catalog.witnesses import (
    BoundWitness,
    audience,
    bound_witness,
    in_span,
    observation,
)
from eaief.services.sources.objects import admitted, object_head

from .embedding import read_embedding_segments

Standing = Literal["superseded", "revoked", "expired"]
_CONTEXT_TEXT = TypeAdapter[str](ContextItem.model_fields["text"].rebuild_annotation())


async def current_object(
    unit: SecurityUnit,
    view: Audience,
    reference: Ref,
    sources: tuple[Ref, ...],
    history: bool,
    at: datetime,
) -> tuple[InformationObject, tuple[Standing, ...]]:
    repo = await unit.repository(InformationObject)
    obj = await repo.get(reference)
    head = await object_head(await source_data(unit), obj.provenance.source, obj.provenance.locator)
    if (
        head is None
        or head.object_ref.id != obj.id
        or head.deleted
        or head.withheld
        or obj.provenance.source not in sources
        or not readable(view, obj)
        or (head.object_ref != reference and not readable(view, await repo.get(head.object_ref)))
        or at < obj.validity.valid_from
        # An earlier revision is read by the rule fetch applies (239.3, finding A).
        or (head.object_ref != reference and not await admitted(unit, reference))
    ):
        raise MissingRecord("Retrieval result unavailable.")
    labels: list[Standing] = []
    if head.object_ref != reference or obj.lifecycle_status == LifecycleStatus.SUPERSEDED:
        labels.append("superseded")
    if obj.lifecycle_status == LifecycleStatus.REVOKED:
        labels.append("revoked")
    if obj.validity.valid_until is not None and obj.validity.valid_until <= at:
        labels.append("expired")
    if labels and not history:
        raise MissingRecord("Retrieval result unavailable.")
    return obj, tuple(labels)


async def witness_objects(
    unit: SecurityUnit,
    view: Audience,
    refs: tuple[Ref, ...],
    sources: tuple[Ref, ...],
    history: bool,
    at: datetime,
) -> dict[Ref, InformationObject]:
    """Recheck the cited witnesses and their source heads by key in the caller's transaction."""
    objects = {}
    data = await catalogue_data(unit)
    for ref in refs:
        witness = await observation(unit, view, await data.witness_hit(ref.id))
        if witness.ref != ref or not witness.readable or witness.withheld:
            raise MissingRecord("Retrieval result unavailable.")
        key = witness.evidence.object_ref
        if key not in objects:
            objects[key], _ = await current_object(unit, view, key, sources, history, at)
    return objects


async def document_label(unit: SecurityUnit, obj: InformationObject) -> JsonObject | None:
    segments = obj.payload.content.unpack().get("segments")
    if not isinstance(segments, list):
        return None
    statuses: set[str] = set()
    for segment in segments:
        if isinstance(segment, dict) and segment.get("locator") == "json:/status":
            status = segment.get("text")
            if isinstance(status, str) and status in ("draft", "withdrawn", "final"):
                statuses.add(status)
    if len(statuses) != 1:
        return None
    record = await (await unit.repository(Source)).get(obj.provenance.source)
    return JsonObject(
        {
            "record_status": statuses.pop(),
            "registered_authority": record.authority.model_dump(mode="json"),
        }
    )


@dataclass(frozen=True)
class CitedSegments:
    witness: BoundWitness
    standing: tuple[ContextStanding, ...]
    items: tuple[ContextItem, ...]
    blank_locators: tuple[str, ...]
    classification: str


async def evidence_segments(
    unit: SecurityUnit, ctx: RequestContext, ref: Ref, at: datetime, known: datetime
) -> CitedSegments:
    """Redeem each WP-07 segment, preserving the locators of visible blank segments."""
    view = await audience(unit, ctx)
    bound = await bound_witness(unit, view, ref, known)
    witness, obj = bound.evidence, bound.obj
    _, labels = await current_object(
        unit, view, witness.object_ref, (obj.provenance.source,), True, at
    )
    status: list[ContextStanding] = [witness.record_status, *labels]
    if bound.superseded and "superseded" not in status:
        status.append("superseded")
    if not in_span(witness.validity.valid_from, witness.validity.valid_until, at):
        if at < witness.validity.valid_from:
            raise MissingRecord("Witness unavailable at the task time.")
        if "expired" not in status:
            status.append("expired")
    segments = obj.payload.content.unpack().get("segments")
    if not isinstance(segments, list):
        raise MissingRecord("The witness has no captured segments.")
    locators = sorted(
        loc
        for part in segments
        if isinstance(part, dict)
        and isinstance(loc := part.get("locator"), str)
        and (loc == bound.locator or loc.startswith(bound.locator + "/"))
    )
    if not locators:
        raise MissingRecord("The registered conclusion has no captured locator.")
    parts = tuple(EmbeddingSegment(object_ref=witness.object_ref, locator=loc) for loc in locators)
    contents = await read_embedding_segments(unit, ctx, parts)
    result = []
    blank = []
    classification = None
    for part, content in zip(parts, contents, strict=True):
        if content is None:
            raise MissingRecord("Cited segment unavailable.")
        classification = content.classification
        try:
            _CONTEXT_TEXT.validate_python(content.text, strict=True)
        except ValidationError:
            blank.append(part.locator)
            continue
        result.append(
            ContextItem(
                evidence=ref,
                object_ref=witness.object_ref,
                locator=part.locator,
                citation=canonical_json(part.model_dump(mode="json")).decode(),
                text=content.text,
                standing=tuple(status),
                kind="evidence",
                pinned=False,
                untrusted=True,
                classification=cast(Classification, content.classification),
                subjects=witness.subjects,
                predicate=witness.predicate,
                authority=witness.authority,
            )
        )
    assert classification is not None  # At least one captured locator was required above.
    return CitedSegments(bound, tuple(status), tuple(result), tuple(blank), classification)
