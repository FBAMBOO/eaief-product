"""Reconstruct a captured object's searchable segments from authoritative store history."""

from eaief.kernel.refs import Ref
from eaief.model import IndexEntry, InformationObject
from eaief.model.payloads import SOURCE_DOCUMENT
from eaief.ports import SecurityUnit
from eaief.ports.source_storage import source_data
from eaief.services.sources.objects import object_head, withdrawn


async def object_entries(
    unit: SecurityUnit, identifier: str, through: int | None = None
) -> tuple[IndexEntry, ...]:
    history = await (await unit.repository(InformationObject)).history(identifier)
    if not history:
        return ()
    latest = history[-1]
    head = await object_head(
        await source_data(unit), latest.provenance.source, latest.provenance.locator
    )
    if not head or head.object_ref.id != identifier or head.deleted or head.withheld:
        return ()
    result = []
    for obj in history:
        if (
            (through is not None and obj.revision > through)
            or obj.payload.type_id != SOURCE_DOCUMENT
            # A withdrawal revision and every revision a deletion follows leave the index (239.3);
            # the head's own revision is decided by the head's flags, checked above.
            or (
                obj.revision != head.object_ref.revision
                and withdrawn(history, obj.revision, head.erased)
            )
        ):
            continue
        items = obj.payload.content.unpack().get("segments")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                text, locator = item.get("text"), item.get("locator")
                if isinstance(text, str) and isinstance(locator, str):
                    result.append(
                        IndexEntry(
                            revision_ref=Ref("information", identifier, obj.revision, obj.tenant),
                            text=text,
                            locator=locator,
                            acl=obj.acl,
                        )
                    )
    return tuple(result)
