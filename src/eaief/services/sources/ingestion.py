"""Leased incremental ingestion over a pair of immutable source snapshots."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import Literal, TypeVar

import anyio

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    DeliveryFailed,
    EAIEFError,
    InvalidValue,
    MissingRecord,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.plugins import Plugin, discover_plugins
from eaief.kernel.refs import Ref
from eaief.kernel.source_errors import SourceRefused, SourceRule, reject_authority
from eaief.model import (
    ChangeCursor,
    InformationObject,
    JsonObject,
    Lease,
    PolicyDecision,
    Snapshot,
    SourcePage,
    SourceRecord,
    Tombstone,
)
from eaief.model.base import Value
from eaief.model.policy import compiled_bundle, reference
from eaief.model.state_machines import SourceState
from eaief.ports import SecurityUnit, SourceConnector, transaction
from eaief.ports.source_manifest import byte_address
from eaief.ports.source_runtime import FeedPosition, check_locator
from eaief.ports.source_storage import SourceData, source_data
from eaief.services.policy.enforcement import active_address

from .archive import StoredArchive, require_lease
from .documents import Documents, IntakeRules, Observation
from .objects import ObjectWriter, QuarantineItem, item_at, object_head, store_item
from .registry import Registration, Sources, _observed, source_ref

Phase = Literal["changes", "deletions", "done"]


class Cursor(Value):
    """Persist the pinned pair and the next unread position of exactly one stream."""

    before: str | None
    snapshot: Snapshot
    phase: Phase = "changes"
    position: str | None = None

    @property
    def pin(self) -> Ref:
        return Ref("other_registered", self.snapshot.id, 1, self.snapshot.tenant)

    def initial(self) -> str:
        return FeedPosition(self.before, self.snapshot.id).encode()

    def next(self, phase: Phase, position: str | None = None) -> "Cursor":
        return Cursor(before=self.before, snapshot=self.snapshot, phase=phase, position=position)

    def advance(self, token: str, last: str) -> None:
        old = FeedPosition.decode(self.position or self.initial())
        try:
            new = FeedPosition.decode(token)
        except InvalidValue:
            raise SourceRefused(SourceRule.IDENTITY) from None
        if (
            (old.before, old.after) != (new.before, new.after)
            or new.last != last
            or new.last <= old.last
        ):
            raise SourceRefused(SourceRule.IDENTITY)


@dataclass(frozen=True)
class RunResult:
    id: str
    source: Ref
    snapshot: Ref
    decision: Ref


@dataclass(frozen=True)
class _Run:
    ctx: RequestContext
    registration: Registration
    decision: PolicyDecision
    lease: Lease
    documents: Documents
    allowed: frozenset[str]

    @property
    def target(self) -> Ref:
        return source_ref(self.registration.source)


Result = TypeVar("Result")


class _InspectionFault(Exception):
    """Carry a parser fault past the connector's per-record refusal handler."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error


async def _levels(
    unit: SecurityUnit, decision: PolicyDecision, record: Registration
) -> frozenset[str]:
    bundle = await (await unit.security()).bundle(decision.policy_epoch)
    if bundle is None:
        raise StorageIntegrity("The permitting policy is unavailable.")
    return compiled_bundle(bundle).lattice.lower.get(
        record.source.classification_ceiling, frozenset()
    )


class Ingestion:
    """Start ordinary governed runs and administer releases against the registered source."""

    def __init__(
        self,
        sources: Sources,
        *,
        batch_size: int = 64,
        lease_seconds: int = 300,
        transport_attempts: int = 3,
        parsers: Mapping[str, Plugin] | None = None,
        lifecycle_context: RequestContext | None = None,
    ) -> None:
        if any(
            type(n) is not int or n < 1 for n in (batch_size, lease_seconds, transport_attempts)
        ):
            raise InvalidValue("Choose positive ingestion bounds.")
        self.sources = sources
        self.policy = sources.policy
        self.batch_size = batch_size
        self.lease_seconds = lease_seconds
        self.transport_attempts = transport_attempts
        self.parsers = discover_plugins("eaief.parsers") if parsers is None else parsers
        self.lifecycle_context = lifecycle_context

    def _documents(self, record: Registration) -> Documents:
        return Documents(
            IntakeRules.read(record.configuration.unpack().get("ingestion", {})), self.parsers
        )

    async def _fetch(self, operation: Callable[[], Awaitable[Result]]) -> Result:
        for attempt in range(self.transport_attempts):
            try:
                return await _observed(operation())
            except SourceRefused:
                raise
            except DeliveryFailed:
                if attempt + 1 == self.transport_attempts:
                    raise
        raise AssertionError("A positive attempt bound is required.")

    async def _begin(self, ctx: RequestContext, target: Ref) -> tuple[_Run, Cursor | None]:
        decision = await self.policy.enforce(ctx, "source.ingest", target)
        async with transaction(self.policy.store, ctx) as unit:
            data = await self.sources.archive._active(unit, target)
            record = await self.sources._read(unit, target)
            # Source revisions share a lease key, including across administrative changes.
            lease = await (await unit.leases()).acquire(
                Ref("source", target.id, 1, ctx.tenant),
                self.policy.ids.new("run"),
                self.lease_seconds,
            )
            active = await data.get("ingestion_runs", target.id, "current")
            tracking = active.unpack() if active else {}
            if active:
                previous = str(tracking["id"])
                row = await data.get("ingestion_runs", target.id, previous)
                if row and row.unpack()["status"] == "running":
                    await data.put(
                        "ingestion_runs",
                        target.id,
                        previous,
                        JsonObject(row.unpack() | {"status": "interrupted"}),
                    )
            tracking["id"] = lease.holder
            await data.put("ingestion_runs", target.id, "current", JsonObject(tracking))
            await data.put(
                "ingestion_runs",
                target.id,
                lease.holder,
                JsonObject(
                    {
                        "status": "running",
                        "decision": decision.id,
                        "source_revision": target.revision,
                    }
                ),
            )
            checkpoint = tracking.get("pending_cursor")
            if checkpoint is None:
                saved = await data.get("ingestion_cursors", target.id, "current")
                checkpoint = saved.unpack() if saved else None
            cursor = (
                Cursor.model_validate_json(canonical_json(checkpoint))
                if checkpoint is not None
                else None
            )
            run = _Run(
                ctx,
                record,
                decision,
                lease,
                self._documents(record),
                await _levels(unit, decision, record),
            )
        return run, cursor

    async def _finish(self, run: _Run, status: str) -> None:
        async with transaction(self.policy.store, run.ctx) as unit:
            data = await source_data(unit)
            active = await data.get("ingestion_runs", run.target.id, "current")
            if active and active.unpack()["id"] == run.lease.holder:
                row = await data.get("ingestion_runs", run.target.id, run.lease.holder)
                if row is None:
                    raise StorageIntegrity("Ingestion run unavailable.")
                await data.put(
                    "ingestion_runs",
                    run.target.id,
                    run.lease.holder,
                    JsonObject(row.unpack() | {"status": status}),
                )
                if run.lease.expires_at > self.policy.clock.now():
                    pending = active.unpack().get("pending_cursor")
                    if status == "interrupted" and pending is not None:
                        # Cancellation leaves its initial position visible to a resuming worker.
                        cursor = Cursor.model_validate_json(canonical_json(pending))
                        await self._save_cursor(data, run.target, cursor)
                        await data.put(
                            "ingestion_runs",
                            run.target.id,
                            "current",
                            JsonObject({"id": run.lease.holder}),
                        )
                    await (await unit.leases()).release(run.lease)

    async def _health(self, run: _Run, state: SourceState) -> Ref:
        if run.registration.source.state == state:
            return run.target
        actor = self.lifecycle_context or run.ctx
        if actor.tenant != run.ctx.tenant:
            raise InvalidValue("The lifecycle principal must belong to the run tenant.")
        # The state change needs its own administrative decision and request binding.
        return await self.sources._update(
            replace(actor, request_id=self.policy.ids.new("req")),
            run.target,
            "admin.source." + state.value,
            JsonObject({"state": state.value}),
            state=state,
            lease=run.lease,
        )

    async def run(self, ctx: RequestContext, target: Ref) -> RunResult:
        run, cursor = await self._begin(ctx, target)
        status = "interrupted"
        try:
            archive = StoredArchive(self.policy.store, self.sources.archive.blobs, run.lease)
            async with self.sources._connector(ctx, run.registration, archive) as connector:
                if cursor is not None and cursor.phase != "done":
                    cursor = await self._drain(run, connector, cursor)
                snap = await self._fetch(lambda: connector.snapshot(ctx))
                reject_authority(snap)
                if (
                    type(snap) is not Snapshot
                    or snap.tenant != ctx.tenant
                    or snap.source != target
                    or snap.revision != 1
                ):
                    raise SourceRefused(SourceRule.IDENTITY)
                async with transaction(self.policy.store, ctx) as unit:
                    data = await archive._active(unit, target)
                    header = await data.get("source_views", target.id, snap.id)
                    if header is None:
                        raise SourceRefused(SourceRule.IDENTITY)
                    fields = header.unpack()
                    if "snapshot" in fields and fields["snapshot"] != snap.model_dump(mode="json"):
                        raise SourceRefused(SourceRule.IDENTITY)
                    latest = await data.get("source_views", target.id, "latest")
                    if latest is None or latest.unpack().get("snapshot") != snap.id:
                        raise StorageConflict("Another capture advanced this source.")
                    if cursor is None or cursor.snapshot.id != snap.id:
                        cursor = Cursor(
                            before=cursor.snapshot.id if cursor else None, snapshot=snap
                        )
                        # Pin the input for retry. Only a committed batch advances its cursor.
                        await data.put(
                            "ingestion_runs",
                            target.id,
                            "current",
                            JsonObject(
                                {
                                    "id": run.lease.holder,
                                    "pending_cursor": cursor.model_dump(mode="json"),
                                }
                            ),
                        )
                cursor = await self._drain(run, connector, cursor)
            current = await self._health(run, SourceState.ACTIVE)
            status = "completed"
            return RunResult(run.lease.holder, current, cursor.pin, reference(run.decision))
        except SourceRefused as error:
            status = "refused"
            await self.sources._refusal(ctx, target, "source.ingest", error.rule)
            raise
        except (_InspectionFault, EAIEFError, OSError, MemoryError, RecursionError) as failure:
            status = "failed"
            await self._health(run, SourceState.DEGRADED)
            if isinstance(failure, _InspectionFault):
                raise failure.error from None
            raise
        finally:
            with anyio.CancelScope(shield=True):
                await self._finish(run, status)

    @staticmethod
    async def _save_cursor(data: SourceData, target: Ref, cursor: Cursor) -> None:
        await data.put(
            "ingestion_cursors", target.id, "current", JsonObject(cursor.model_dump(mode="json"))
        )

    async def _drain(self, run: _Run, connector: SourceConnector, cursor: Cursor) -> Cursor:
        while cursor.phase != "done":
            position = ChangeCursor(
                id=self.policy.ids.new("cur"),
                revision=1,
                tenant=run.ctx.tenant,
                created_at=self.policy.clock.now(),
                created_by=run.ctx.principal,
                source=run.target,
                position=cursor.position or cursor.initial(),
            )
            changes: list[tuple[Observation, int | None] | SourceRule] = []
            deletions: tuple[Tombstone, ...] = ()
            if cursor.phase == "changes":
                page = await self._fetch(
                    partial(connector.change_feed, run.ctx, position, self.batch_size)
                )
                reject_authority(page)
                if type(page) is not SourcePage or len(page.records) > self.batch_size:
                    raise SourceRefused(SourceRule.IDENTITY)
                for record in page.records:
                    try:
                        changes.append(await self._inspect(run, cursor, record))
                    except SourceRefused as error:
                        changes.append(error.rule)
                token = page.next_cursor
                if token is not None:
                    if not page.records:
                        raise SourceRefused(SourceRule.IDENTITY)
                    cursor.advance(token, page.records[-1].locator)
                following = cursor.next("changes" if token is not None else "deletions", token)
            else:
                deletions = await self._fetch(
                    partial(connector.tombstones, run.ctx, position, self.batch_size)
                )
                if type(deletions) is not tuple or len(deletions) > self.batch_size:
                    raise SourceRefused(SourceRule.IDENTITY)
                following = cursor
                for deletion in deletions:
                    if type(deletion) is not Tombstone or deletion.position is None:
                        raise SourceRefused(SourceRule.IDENTITY)
                    following.advance(deletion.position, deletion.locator)
                    following = following.next("deletions", deletion.position)
                if len(deletions) < self.batch_size:
                    following = following.next("done")
            async with transaction(self.policy.store, run.ctx) as unit:
                await require_lease(unit, run.lease)
                data = await self.sources.archive._active(unit, run.target)
                writer = ObjectWriter(
                    run.ctx,
                    self.policy.ids,
                    cursor.snapshot.source,
                    reference(run.decision),
                    self.policy.clock.now(),
                )
                for result in changes:
                    if isinstance(result, SourceRule):
                        await self.sources._record_refusal(
                            unit, run.ctx, run.target, "source.ingest", result
                        )
                    else:
                        observation, size = result
                        if observation.reason == "invalid_locator":
                            await self.sources._record_refusal(
                                unit, run.ctx, run.target, "source.ingest", SourceRule.LOCATOR
                            )
                        await writer.observe(unit, observation, size)
                for deletion in deletions:
                    try:
                        await self._check_deletion(data, cursor, deletion)
                    except SourceRefused as error:
                        await self.sources._record_refusal(
                            unit, run.ctx, run.target, "source.ingest", error.rule
                        )
                    else:
                        await writer.delete(unit, deletion)
                await self._save_cursor(data, run.target, following)
                if cursor.phase == "changes" and cursor.position is None:
                    await data.put(
                        "ingestion_runs",
                        run.target.id,
                        "current",
                        JsonObject({"id": run.lease.holder}),
                    )
            cursor = following
        return cursor

    async def _inspect(
        self, run: _Run, cursor: Cursor, record: SourceRecord
    ) -> tuple[Observation, int | None]:
        self.sources._check_record(record, cursor.pin, cursor.snapshot.source)
        try:
            entry = await self.sources.archive.entry(
                run.ctx, run.target, cursor.pin, record.locator
            )
        except MissingRecord:
            raise SourceRefused(SourceRule.LOCATOR) from None
        metadata = entry.metadata.unpack()
        if (
            record.media_type != entry.media_type
            or record.refusal != entry.refusal
            or (record.source is not None and record.source != cursor.snapshot.source)
            or (
                "classification" in metadata and metadata["classification"] != record.classification
            )
            or ("acl" in metadata and metadata["acl"] != list(record.acl))
        ):
            raise SourceRefused(SourceRule.IDENTITY)
        if entry.refusal is None:
            try:
                raw = record.raw_bytes(entry.size or 0)
            except InvalidValue:
                raise SourceRefused(SourceRule.IDENTITY) from None
            if len(raw) != entry.size or byte_address(raw) != entry.content_digest:
                raise SourceRefused(SourceRule.IDENTITY)
        try:
            result = await run.documents.inspect(
                run.ctx, record, entry, run.registration.source.classification_ceiling, run.allowed
            )
        except SourceRefused as error:
            # A parser's transport refusal is an operational fault, not connector evidence.
            raise _InspectionFault(error) from error
        return result, entry.size

    @staticmethod
    async def _check_deletion(data: SourceData, cursor: Cursor, deletion: Tombstone) -> None:
        reject_authority(deletion)
        if deletion.source != cursor.snapshot.source or deletion.tenant != cursor.snapshot.tenant:
            raise SourceRefused(SourceRule.IDENTITY)
        try:
            check_locator(deletion.locator)
        except InvalidValue:
            raise SourceRefused(SourceRule.LOCATOR) from None
        owner = deletion.source.id + "/"
        if (
            not cursor.before
            or not await data.get("source_entries", owner + cursor.before, deletion.locator)
            or await data.get("source_entries", owner + cursor.snapshot.id, deletion.locator)
        ):
            raise SourceRefused(SourceRule.LOCATOR)

    async def read(self, ctx: RequestContext, source: Ref, locator: str) -> InformationObject:
        """Read the current object; a withdrawn or quarantined locator is unavailable."""
        await self.policy.enforce(ctx, "source.read", source)
        async with transaction(self.policy.store, ctx, False) as unit:
            head = await object_head(await source_data(unit), source, locator)
            if source.kind != "source" or head is None or head.deleted or head.withheld:
                raise MissingRecord("Information object unavailable.")
            return await (await unit.repository(InformationObject)).get(head.object_ref)

    async def quarantine(
        self, ctx: RequestContext, source: Ref, snapshot: Ref, locator: str
    ) -> QuarantineItem:
        await self.policy.enforce(ctx, "admin.quarantine.read", source)
        async with transaction(self.policy.store, ctx, False) as unit:
            return await item_at(await source_data(unit), source, snapshot, locator)

    async def release(self, ctx: RequestContext, source: Ref, snapshot: Ref, locator: str) -> bool:
        """Recheck a pinned item under current configuration before an administrative write."""
        decision = await self.policy.enforce(ctx, "admin.quarantine.release", source)
        async with transaction(self.policy.store, ctx, False) as unit:
            data = await self.sources.archive._active(unit, source)
            item = await item_at(data, source, snapshot, locator)
            registration = await self.sources._read(unit, source)
            allowed = await _levels(unit, decision, registration)
        entry = await self.sources.archive.entry(ctx, source, snapshot, locator)
        record = await entry.record(ctx, snapshot, self.sources.archive.blobs)
        record = SourceRecord.model_validate(
            record.model_dump()
            | {"classification": item.classification, "acl": item.acl, "snapshot": snapshot}
        )
        inspected = await self._documents(registration).inspect(
            ctx, record, entry, registration.source.classification_ceiling, allowed
        )

        async def apply(unit: SecurityUnit) -> JsonObject:
            data = await self.sources.archive._active(unit, source)
            current = await item_at(data, source, snapshot, locator)
            if current.released:
                return JsonObject({"released": True})
            latest = await data.get("source_views", source.id, "latest")
            latest_id = latest.unpack()["snapshot"] if latest else None
            live = await data.get("source_entries", source.id + "/" + str(latest_id), locator)
            if live != entry.document() or inspected.reason is not None:
                return JsonObject({"released": False})
            # Recheck policy classification if authority changed during preparation.
            state = await unit.security()

            if await active_address(state) != decision.policy_epoch:
                raise StorageConflict("Policy changed during quarantine release.")
            writer = ObjectWriter(
                ctx, self.policy.ids, item.source, item.decision, item.retrieved_at
            )
            await writer.observe(unit, inspected, entry.size)
            await store_item(
                data,
                QuarantineItem.model_validate_json(
                    canonical_json(item.model_dump(mode="json") | {"released": True})
                ),
            )
            return JsonObject({"released": True})

        outcome = await self.policy.change(
            ctx,
            "admin.quarantine.release",
            source,
            JsonObject({"snapshot": snapshot.id, "locator": locator}),
            apply,
        )
        return outcome.unpack()["released"] is True
