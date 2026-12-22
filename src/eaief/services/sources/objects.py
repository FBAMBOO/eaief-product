"""Transactional revisions, withdrawals and quarantine observations for a source locator."""

from pydantic import Field

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, StorageIntegrity
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import (
    Event,
    InformationObject,
    JsonObject,
    Provenance,
    RevisionNotice,
    Tombstone,
    TypeDefinition,
    Validity,
)
from eaief.model.base import Instant, Value
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.ports import SecurityUnit
from eaief.ports.source_storage import SourceData, payload_registry, source_data

from .documents import Observation


class Head(Value):
    locator: str
    object_ref: Ref
    address: str
    deleted: bool = False
    withheld: bool = False

    quarantine_snapshot: Ref | None = None


class QuarantineItem(Value):
    source: Ref
    snapshot: Ref
    locator: str
    reason: str
    exception_type: str | None = Field(default=None, exclude_if=lambda value: value is None)
    content_digest: str | None
    observed_size: int | None
    decision: Ref
    retrieved_at: Instant
    classification: str
    acl: tuple[str, ...]
    released: bool = False


async def object_head(data: SourceData, source: Ref, locator: str) -> Head | None:
    row = await data.get("object_heads", source.id, digest(locator))
    if row is None:
        return None
    head = Head.model_validate_json(canonical_json(row.unpack()))
    if head.locator != locator or head.object_ref.tenant != source.tenant:
        raise StorageIntegrity("The object head does not match its source index.")
    return head


async def reachable(
    unit: SecurityUnit,
    source: Ref,
    locator: str,
    *,
    snapshot: Ref | None = None,
    registration: int | None = None,
) -> bool:
    """Whether content captured for a locator may still reach an ordinary reader (ruling 239.3).

    The decision is by object and revision. A raw revision that a withdrawal (deletion by
    tombstone or by request, or quarantine) follows is unreachable for good. Only revisions
    admitted after the last withdrawal are readable, through the snapshot that captured them and
    its descendants, or through a registration no older than the admitting source revision.
    """
    data = await source_data(unit)
    head = await object_head(data, source, locator)
    if head is None:
        return True
    history = await (await unit.repository(InformationObject)).history(head.object_ref.id)
    withdrawals = [o.revision for o in history if o.lifecycle_status == LifecycleStatus.REVOKED]
    if not withdrawals:
        return True
    if head.deleted or head.withheld:
        return False
    last = max(withdrawals)
    live = [o for o in history if o.revision > last]
    if not live:
        return False
    if registration is not None:
        return registration >= min(live, key=lambda o: o.revision).provenance.source.revision
    if snapshot is None:
        return True
    captured: dict[str, int] = {}
    for o in history:
        if o.lifecycle_status != LifecycleStatus.REVOKED:
            at = o.provenance.snapshot.id
            captured[at] = max(captured.get(at, 0), o.revision)
    # The content a snapshot holds is the latest raw revision captured at or before it, found by
    # walking the source's linear header chain back to the nearest snapshot that admitted one.
    step: str | None = snapshot.id
    seen: set[str] = set()
    while step is not None and step not in seen:
        seen.add(step)
        if step in captured:
            return captured[step] > last
        header = await data.get("source_views", source.id, step)
        previous = header.unpack().get("previous") if header else None
        step = previous if isinstance(previous, str) else None
    return False


async def save_head(data: SourceData, source: Ref, head: Head) -> None:
    await data.put(
        "object_heads", source.id, digest(head.locator), JsonObject(head.model_dump(mode="json"))
    )


async def item_at(data: SourceData, source: Ref, snapshot: Ref, locator: str) -> QuarantineItem:
    if snapshot.tenant != source.tenant:
        raise MissingRecord("Quarantine item unavailable.")
    row = await data.get("source_quarantine", source.id + "/" + snapshot.id, digest(locator))
    if row:
        item = QuarantineItem.model_validate_json(canonical_json(row.unpack()))
        if (item.locator, item.snapshot, item.source.id, item.source.tenant) == (
            locator,
            snapshot,
            source.id,
            source.tenant,
        ):
            return item
    raise MissingRecord("Quarantine item unavailable.")


async def store_item(data: SourceData, item: QuarantineItem) -> None:
    await data.put(
        "source_quarantine",
        item.source.id + "/" + item.snapshot.id,
        digest(item.locator),
        JsonObject(item.model_dump(mode="json")),
    )


class ObjectWriter:
    """Apply one result inside the caller's batch, together with its outbox notice."""

    def __init__(
        self, ctx: RequestContext, ids: IdGenerator, source: Ref, decision: Ref, now: Instant
    ) -> None:
        self.ctx = ctx
        self.ids = ids
        self.source = source
        self.decision = decision
        self.now = now

    async def append(self, unit: SecurityUnit, obj: InformationObject, reason: str) -> Ref:
        await (await unit.repository(InformationObject)).append(obj, obj.revision - 1)
        ref = Ref("information", obj.id, obj.revision, self.ctx.tenant)
        await (await unit.outbox()).append(
            Event(
                id=self.ids.new("evt"),
                tenant=self.ctx.tenant,
                revision=1,
                createdat=self.now,
                createdby=self.ctx.principal,
                time=self.now,
                subject=obj.id,
                source="urn:eaief:ingestion",
                type="eaief.information.validated.v1",
                data=RevisionNotice(
                    kind="revision", record=ref, evidence=(self.decision,), reason=reason
                ),
            )
        )
        return ref

    async def observe(
        self, unit: SecurityUnit, observation: Observation, observed_size: int | None
    ) -> None:
        data = await source_data(unit)
        record = observation.record
        head = await object_head(data, self.source, record.locator)
        if observation.reason is not None:
            await store_item(
                data,
                QuarantineItem(
                    source=self.source,
                    snapshot=record.snapshot,
                    locator=record.locator,
                    reason=observation.reason,
                    exception_type=observation.exception_type,
                    content_digest=observation.address,
                    observed_size=observed_size,
                    decision=self.decision,
                    retrieved_at=self.now,
                    classification=observation.classification,
                    acl=record.acl,
                ),
            )
            if head is not None and not head.deleted and head.quarantine_snapshot is None:
                ref = await self._withdraw(unit, head, f"Source quarantine: {observation.reason}.")
                await save_head(
                    data,
                    self.source,
                    Head(
                        locator=head.locator,
                        object_ref=ref,
                        address=head.address,
                        withheld=True,
                        quarantine_snapshot=record.snapshot,
                    ),
                )
            return
        assert observation.payload is not None and observation.address is not None
        if (
            head is not None
            and not head.deleted
            and not head.withheld
            and head.address == observation.address
        ):
            return
        obj = InformationObject(
            id=head.object_ref.id if head else self.ids.new("obj"),
            tenant=self.ctx.tenant,
            revision=head.object_ref.revision + 1 if head else 1,
            created_at=self.now,
            created_by=self.ctx.principal,
            subjects=(),
            payload=observation.payload,
            provenance=Provenance(
                source=self.source,
                snapshot=record.snapshot,
                locator=record.locator,
                content_digest=observation.address,
                retrieved_at=self.now,
                access_decision=self.decision,
            ),
            acl=record.acl,
            classification=observation.classification,
            validity=Validity(valid_from=self.now, recorded_at=self.now),
            epistemic_status=EpistemicStatus.OBSERVED,
            lifecycle_status=LifecycleStatus.RAW,
        )
        ref = await self.append(unit, obj, "Source record ingested.")
        await save_head(
            data,
            self.source,
            Head(locator=record.locator, object_ref=ref, address=observation.address),
        )

    async def _withdraw(self, unit: SecurityUnit, head: Head, reason: str) -> Ref:
        previous = await (await unit.repository(InformationObject)).get(head.object_ref)
        fields = previous.model_dump(mode="json", exclude={"digest"})
        fields.update(
            revision=previous.revision + 1,
            created_at=self.now.isoformat(),
            created_by=self.ctx.principal,
            lifecycle_status=LifecycleStatus.REVOKED.value,
        )
        registry = await payload_registry(
            await source_data(unit),
            await unit.repository(TypeDefinition),
            self.ctx.tenant,
            previous.payload.type_id,
            previous.payload.type_revision,
        )
        removed = InformationObject.model_validate_json(canonical_json(fields), context=registry)
        return await self.append(unit, removed, reason)

    async def delete(self, unit: SecurityUnit, tombstone: Tombstone) -> None:
        from eaief.services.context.invalidation import invalidate
        from eaief.services.knowledge.notices import issue

        data = await source_data(unit)
        head = await object_head(data, self.source, tombstone.locator)
        if head is None or head.deleted:
            return
        await (await unit.repository(Tombstone)).append(tombstone, 0)
        ref = await self._withdraw(unit, head, "Source locator withdrawn.")
        await save_head(
            data,
            self.source,
            Head(locator=head.locator, object_ref=ref, address=head.address, deleted=True),
        )
        affected = await invalidate(unit, self.ctx, head.object_ref, "erased", self.ids, self.now)
        await issue(
            unit,
            self.ctx,
            self.ids,
            self.now,
            self.decision,
            head.object_ref,
            "erased",
            affected,
            applied=True,
        )
