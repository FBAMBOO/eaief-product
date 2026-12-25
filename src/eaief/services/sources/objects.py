"""Transactional revisions, withdrawals and quarantine observations for a source locator."""

from collections.abc import Sequence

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
    Snapshot,
    Tombstone,
    TypeDefinition,
    Validity,
)
from eaief.model.base import Instant, Value
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.ports import SecurityUnit
from eaief.ports.source_storage import SourceData, payload_registry, source_data

from .documents import Observation
from .settings import registered_value


class Head(Value):
    locator: str
    object_ref: Ref
    address: str
    deleted: bool = False
    withheld: bool = False

    quarantine_snapshot: Ref | None = None
    # The revisions that withdrew the object by deletion, by tombstone or by request (239.3). A
    # head written before this field existed carries None, and every withdrawal it has is read as
    # a deletion, failing closed.
    erased: tuple[int, ...] | None = Field(default=None, exclude_if=lambda value: value is None)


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


def withdrawn(
    history: Sequence[InformationObject], revision: int, erased: tuple[int, ...] | None
) -> bool:
    """Whether this earlier revision of the object is withdrawn from every ordinary read (239.3).

    This is the one rule for every read of captured content; the revision the head names is
    decided by the head's deleted and withheld flags instead. A withdrawal revision itself carries
    no readable content. A revision that a deletion follows, by tombstone or by request, is
    unreachable for good, whatever is admitted later at the same locator. A quarantine is not a
    deletion: releasing it makes the earlier revisions readable again. `erased` lists the deletion
    revisions recorded on the head; None, for a head written before they were recorded, reads
    every withdrawal as a deletion.
    """
    revoked = [o.revision for o in history if o.lifecycle_status == LifecycleStatus.REVOKED]
    marks = revoked if erased is None else erased
    return revision in revoked or any(mark >= revision for mark in marks)


def erasures(head: Head | None, history: Sequence[InformationObject]) -> tuple[int, ...]:
    """The deletion revisions a rewritten head carries forward; a head without the record converts
    every earlier withdrawal into a deletion, failing closed."""
    if head is None:
        return ()
    if head.erased is not None:
        return head.erased
    return tuple(o.revision for o in history if o.lifecycle_status == LifecycleStatus.REVOKED)


async def admitted(unit: SecurityUnit, ref: Ref) -> bool:
    """Whether one stored revision of an information object may reach an ordinary reader."""
    history = await (await unit.repository(InformationObject)).history(ref.id)
    if not any(o.revision == ref.revision for o in history):
        return False
    latest = history[-1].provenance
    head = await object_head(await source_data(unit), latest.source, latest.locator)
    if head is not None and head.object_ref == ref:
        # The head's own revision is decided by the head, as every other reader decides it.
        return not (head.deleted or head.withheld)
    return not withdrawn(history, ref.revision, head.erased if head else None)


async def _quarantined(data: SourceData, source: Ref, snapshot: str, locator: str) -> bool:
    """Whether this capture of the locator is quarantined and not released (ruling 251.2).

    Only a record that names the locator and says it is released lets the capture through."""
    row = await data.get("source_quarantine", source.id + "/" + snapshot, digest(locator))
    if row is None:
        return False
    item = row.unpack()
    return item.get("locator") != locator or item.get("released") is not True


async def _served(
    data: SourceData,
    source: Ref,
    locator: str,
    snapshot: str,
    history: Sequence[InformationObject],
    erased: tuple[int, ...] | None,
) -> bool:
    """Whether the content a snapshot holds for the locator may reach an ordinary reader.

    That content is the latest raw revision captured at or before the snapshot, found by walking
    the source's linear header chain back to the nearest snapshot that admitted one. A capture
    met first that is quarantined and not released holds other content, which stays withheld.
    """
    captured: dict[str, int] = {}
    for o in history:
        if o.lifecycle_status != LifecycleStatus.REVOKED:
            at = o.provenance.snapshot.id
            captured[at] = max(captured.get(at, 0), o.revision)
    step: str | None = snapshot
    seen: set[str] = set()
    while step is not None and step not in seen:
        seen.add(step)
        if await _quarantined(data, source, step, locator):
            return False
        if step in captured:
            return not withdrawn(history, captured[step], erased)
        header = await data.get("source_views", source.id, step)
        previous = header.unpack().get("previous") if header else None
        step = previous if isinstance(previous, str) else None
    return False


async def _captures(data: SourceData, source: Ref, locator: str, registration: int) -> list[str]:
    """The snapshots nearest to a registration, on either side, that captured its own value.

    A state change registers the same inputs again without a capture, so the capture that decides
    a registration may belong to an earlier or a later source revision."""
    latest = await data.get("source_views", source.id, "latest")
    step = latest.unpack().get("snapshot") if latest else None
    before: tuple[str, int] | None = None
    after: tuple[str, int] | None = None
    seen: set[str] = set()
    while isinstance(step, str) and step not in seen:
        seen.add(step)
        header = await data.get("source_views", source.id, step)
        if header is None:
            raise StorageIntegrity("The snapshot chain of this source is incomplete.")
        fields = header.unpack()
        revision = Snapshot.model_validate_json(canonical_json(fields["snapshot"])).source.revision
        if revision >= registration:
            after = (step, revision)
        if revision <= registration:
            before = (step, revision)
            break
        step = fields.get("previous")
    value = await registered_value(data, source.id, registration, locator)
    return [
        snapshot
        for snapshot, revision in dict.fromkeys(c for c in (before, after) if c is not None)
        if await registered_value(data, source.id, revision, locator) == value
    ]


async def reachable(
    unit: SecurityUnit,
    source: Ref,
    locator: str,
    *,
    snapshot: Ref | None = None,
    registration: int | None = None,
) -> bool:
    """Whether content captured for a locator may still reach an ordinary reader (ruling 239.3).

    The decision is by object and revision, by `withdrawn`. A raw revision that a deletion
    follows is unreachable for good; a locator withheld now is unreachable until it is released.
    A readable revision is read through the snapshot that captured it and its descendants, or
    through a registration no older than the source revision that admitted it. Content captured
    in quarantine stays withheld until that capture is released, whatever is admitted later at
    the same locator (251.2): the three reads apply this through `_served`, a registration for
    the captures nearest to it that hold its own value.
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
    live = [o for o in history if not withdrawn(history, o.revision, head.erased)]
    if not live:
        return False
    if registration is not None:
        if registration < min(live, key=lambda o: o.revision).provenance.source.revision:
            return False
        for capture in await _captures(data, source, locator, registration):
            if not await _served(data, source, locator, capture, history, head.erased):
                return False
        return True
    if snapshot is None:
        return True
    return await _served(data, source, locator, snapshot.id, history, head.erased)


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
                erased = await self._erasures(unit, head)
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
                        erased=erased,
                    ),
                )
                await self._withdrawn(unit, head.object_ref)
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
        erased = await self._erasures(unit, head)
        ref = await self.append(unit, obj, "Source record ingested.")
        await save_head(
            data,
            self.source,
            Head(
                locator=record.locator, object_ref=ref, address=observation.address, erased=erased
            ),
        )

    @staticmethod
    async def _erasures(unit: SecurityUnit, head: Head | None) -> tuple[int, ...]:
        if head is None or head.erased is not None:
            return erasures(head, ())
        history = await (await unit.repository(InformationObject)).history(head.object_ref.id)
        return erasures(head, history)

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

    async def _withdrawn(self, unit: SecurityUnit, obj: Ref) -> None:
        """A source quarantine of an accepted object is a withdrawal (229.34, 245.4.6).

        Packages holding the object are invalidated, the loss of footing is recorded and a notice
        is issued, all in this transaction; the governed pass quarantines the knowledge resting
        on the object and tells its tasks and deliveries. Releasing the quarantine admits a new
        revision of the object and restores no knowledge item.
        """
        from eaief.services.context.invalidation import invalidate
        from eaief.services.knowledge.notices import issue

        affected = await invalidate(unit, self.ctx, obj, "withdrawn", self.ids, self.now)
        await issue(
            unit,
            self.ctx,
            self.ids,
            self.now,
            self.decision,
            obj,
            "withdrawn",
            affected,
            applied=True,
        )

    async def delete(self, unit: SecurityUnit, tombstone: Tombstone) -> None:
        from eaief.services.context.invalidation import invalidate
        from eaief.services.knowledge.notices import issue

        data = await source_data(unit)
        head = await object_head(data, self.source, tombstone.locator)
        if head is None or head.deleted:
            return
        await (await unit.repository(Tombstone)).append(tombstone, 0)
        erased = await self._erasures(unit, head)
        ref = await self._withdraw(unit, head, "Source locator withdrawn.")
        await save_head(
            data,
            self.source,
            Head(
                locator=head.locator,
                object_ref=ref,
                address=head.address,
                deleted=True,
                erased=(*erased, ref.revision),
            ),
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
