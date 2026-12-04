"""Check retrieval citations against their stored source revision and current object head."""

from datetime import datetime
from typing import Literal

from eaief.kernel.errors import MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import InformationObject, JsonObject, Source
from eaief.model.information import LifecycleStatus
from eaief.model.object_access import Audience, readable
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import catalogue_data
from eaief.ports.source_storage import source_data
from eaief.services.catalog.witnesses import observation
from eaief.services.sources.objects import object_head

Standing = Literal["superseded", "revoked", "expired"]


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
