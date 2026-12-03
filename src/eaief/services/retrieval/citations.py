"""Check retrieval citations against their stored source revision and current object head."""

from datetime import datetime
from typing import Literal

from eaief.kernel.errors import MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import InformationObject, JsonObject, Source
from eaief.model.information import LifecycleStatus
from eaief.model.object_access import Audience, readable
from eaief.ports import SecurityUnit
from eaief.ports.source_storage import source_data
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
        or not readable(view, await repo.get(head.object_ref))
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
