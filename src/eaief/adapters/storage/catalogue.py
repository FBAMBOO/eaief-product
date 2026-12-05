"""Indexed catalogue lookups inside the current tenant's transaction."""

import json
from datetime import UTC, datetime, timedelta

import anyio
from sqlalchemy import and_, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import ConfigurationError, StorageBusy, StorageConflict, StorageIntegrity
from eaief.model import Evidence, JsonObject, PolicyAuditRecord, PolicyDecision
from eaief.ports.catalogue_storage import EvidenceHit, PendingNotice, claim_key, micros

from . import sqlite
from .connection import Scope, connection_errors
from .outbox import read_event_row
from .records import RevisionRepository, decode
from .schema import audit_entries, catalogue_indexes, outbox

bindings = catalogue_indexes["catalogue_bindings"]
positions = catalogue_indexes["catalogue_positions"]
history = catalogue_indexes["catalogue_evidence"]
clock = catalogue_indexes["catalogue_clock"]
records = catalogue_indexes["catalogue_records"]


async def reserve_sqlite_snapshot(connection: AsyncConnection, configured_timeout: int) -> None:
    """Try the catalogue reader's reservation and restore this pooled connection's busy handler."""
    with anyio.CancelScope(shield=True):
        timeout = (await connection.exec_driver_sql("PRAGMA busy_timeout")).scalar_one()
        if type(timeout) is not int or timeout != configured_timeout:
            raise ConfigurationError("The SQLite busy timeout differs from the configured value.")
        try:
            await connection.exec_driver_sql("PRAGMA busy_timeout=0")
            async with connection_errors():
                await sqlite.bind_context(connection, True, 0)
        except StorageBusy as error:
            raise StorageConflict(
                "The catalogue snapshot conflicts with a writer. Retry the read."
            ) from error
        finally:
            # SQLite does not bind PRAGMA values. Restore the exact integer read from this handle.
            await connection.exec_driver_sql(f"PRAGMA busy_timeout={timeout:d}")


class SQLCatalogueData:
    """Bind field declarations, verified notices and evidence indexes to one tenant connection."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    async def generation(self) -> int | None:
        """The last committed catalogue recording time in this tenant."""
        with self.scope.operation():
            value = await self.scope.db.scalar(
                select(clock.c.recorded_at).filter_by(tenant=self.scope.tenant)
            )
            return int(value) if value is not None else None

    async def record_time(self, physical: datetime) -> datetime:
        """Reserve the next commit instant under the tenant writer, including across clock rollback.

        Ordinary policy decisions already bound the knowledge time a reader may serve. Consume
        their immutable audit tail only on a write. Readers never update a catalogue watermark.
        """
        with self.scope.operation(write=True):
            tenant = self.scope.tenant
            old = (
                await self.scope.db.execute(select(clock).filter_by(tenant=tenant))
            ).one_or_none()
            instant = micros(physical)
            sequence = 0
            if old is not None:
                instant = max(instant, old.recorded_at + 1)
                sequence = old.audit_sequence
            tail = await self.scope.db.execute(
                select(audit_entries.c.sequence, audit_entries.c.wire)
                .where(audit_entries.c.tenant == tenant, audit_entries.c.sequence > sequence)
                .order_by(audit_entries.c.sequence)
            )
            decisions = RevisionRepository(self.scope, PolicyDecision)
            for next_sequence, raw in tail:
                sequence = next_sequence
                if json.loads(raw).get("action") == "catalogue.resolve":
                    audit = decode(PolicyAuditRecord, raw, self.scope)
                    decision = await decisions.get(audit.decision)
                    instant = max(instant, micros(decision.created_at) + 1)
            statement = (
                insert(clock).values(tenant=tenant)
                if old is None
                else update(clock).filter_by(tenant=tenant)
            )
            await self.scope.db.execute(
                statement.values(recorded_at=instant, audit_sequence=sequence)
            )
            return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=instant)

    async def entries(self, kind: str, key: str | None, known: datetime) -> tuple[JsonObject, ...]:
        with self.scope.operation():
            query = select(records.c.document).where(
                records.c.tenant == self.scope.tenant,
                records.c.kind == kind,
                records.c.recorded_at <= micros(known),
            )
            if key is not None:
                query = query.where(records.c.key == key)
            rows = await self.scope.db.scalars(
                query.order_by(records.c.recorded_at, records.c.identifier)
            )
            return tuple(JsonObject(json.loads(raw)) for raw in rows)

    async def enter(
        self, kind: str, key: str, identifier: str, recorded: datetime, document: JsonObject
    ) -> None:
        with self.scope.operation(write=True):
            await self.scope.db.execute(
                insert(records).values(
                    tenant=self.scope.tenant,
                    kind=kind,
                    key=key,
                    identifier=identifier,
                    recorded_at=micros(recorded),
                    document=canonical_json(document.unpack()),
                )
            )

    async def binding(self, key: str) -> JsonObject | None:
        with self.scope.operation():
            raw = await self.scope.db.scalar(
                select(bindings.c.document).filter_by(tenant=self.scope.tenant, binding=key)
            )
            return JsonObject(json.loads(raw)) if raw is not None else None

    async def add_binding(self, key: str, declaration: JsonObject) -> None:
        with self.scope.operation(write=True):
            await self.scope.db.execute(
                insert(bindings).values(
                    tenant=self.scope.tenant,
                    binding=key,
                    document=canonical_json(declaration.unpack()),
                )
            )

    async def pending(self, key: str, limit: int) -> tuple[PendingNotice, ...]:
        with self.scope.operation():
            join = outbox.outerjoin(
                positions,
                and_(
                    positions.c.tenant == outbox.c.tenant,
                    positions.c.binding == key,
                    positions.c.subject == outbox.c.subject,
                ),
            )
            # Per-stream positions cope with later commits that carry a smaller event UUID.
            # Process at most one revision per object at a recording instant.
            rows = await self.scope.db.execute(
                select(outbox, positions.c.withheld)
                .select_from(join)
                .where(
                    outbox.c.tenant == self.scope.tenant,
                    outbox.c.subject.startswith("obj_", autoescape=True),
                    outbox.c.sequence == func.coalesce(positions.c.sequence, 0) + 1,
                )
                .order_by(outbox.c.subject)
                .limit(limit)
            )
            return tuple(
                PendingNotice(
                    read_event_row(self.scope, row), row["sequence"], bool(row["withheld"])
                )
                for row in rows.mappings()
            )

    async def advance(self, key: str, notice: PendingNotice, withheld: bool) -> None:
        with self.scope.operation(write=True):
            where = dict(tenant=self.scope.tenant, binding=key, subject=notice.event.subject)
            values = dict(sequence=notice.sequence, withheld=withheld)
            if notice.sequence == 1:
                await self.scope.db.execute(insert(positions).values(**where, **values))
            else:
                change = await self.scope.db.execute(
                    update(positions)
                    .filter_by(**where, sequence=notice.sequence - 1)
                    .values(**values)
                )
                if change.rowcount != 1:
                    raise StorageConflict("The catalogue stream position changed.")

    async def open_evidence(self, key: str, object_id: str) -> tuple[str, ...]:
        with self.scope.operation():
            return tuple(
                await self.scope.db.scalars(
                    select(history.c.identifier)
                    .filter_by(
                        tenant=self.scope.tenant,
                        binding=key,
                        object_id=object_id,
                        superseded_at=None,
                    )
                    .order_by(history.c.identifier)
                )
            )

    async def add_evidence(self, key: str, evidence: Evidence) -> None:
        with self.scope.operation(write=True):
            span = evidence.validity
            await self.scope.db.execute(
                insert(history).values(
                    tenant=self.scope.tenant,
                    identifier=evidence.id,
                    binding=key,
                    object_id=evidence.object_ref.id,
                    claim=claim_key(evidence.subjects, evidence.predicate),
                    predicate=evidence.predicate,
                    valid_from=micros(span.valid_from),
                    valid_until=micros(span.valid_until) if span.valid_until else None,
                    recorded_at=micros(span.recorded_at),
                    superseded_at=None,
                )
            )

    async def close_evidence(self, key: str, identifier: str, at: datetime) -> None:
        with self.scope.operation(write=True):
            changed = await self.scope.db.execute(
                update(history)
                .filter_by(
                    tenant=self.scope.tenant, binding=key, identifier=identifier, superseded_at=None
                )
                .where(history.c.recorded_at < micros(at))
                .values(superseded_at=micros(at))
            )
            if changed.rowcount != 1:
                raise StorageConflict(
                    "A correction needs an open predecessor and a later recording instant."
                )

    async def open_for(self, identifier: str) -> tuple[str, str] | None:
        with self.scope.operation():
            row = (
                await self.scope.db.execute(
                    select(history.c.binding, history.c.object_id).filter_by(
                        tenant=self.scope.tenant, identifier=identifier, superseded_at=None
                    )
                )
            ).one_or_none()
            return (row.binding, row.object_id) if row else None

    async def witness_binding(self, identifier: str) -> JsonObject | None:
        """Read the immutable declaration for this witness, including closed historical rows."""
        with self.scope.operation():
            raw = await self.scope.db.scalar(
                select(bindings.c.document)
                .join(
                    history,
                    and_(
                        bindings.c.tenant == history.c.tenant,
                        bindings.c.binding == history.c.binding,
                    ),
                )
                .where(history.c.tenant == self.scope.tenant, history.c.identifier == identifier)
            )
            return JsonObject(json.loads(raw)) if raw is not None else None

    async def witness_hit(self, identifier: str) -> EvidenceHit:
        with self.scope.operation():
            row = (
                await self.scope.db.execute(
                    select(history.c.identifier, positions.c.withheld)
                    .join(
                        positions,
                        and_(
                            history.c.tenant == positions.c.tenant,
                            history.c.binding == positions.c.binding,
                            history.c.object_id == positions.c.subject,
                        ),
                    )
                    .where(
                        history.c.tenant == self.scope.tenant, history.c.identifier == identifier
                    )
                )
            ).one_or_none()
            if row is None:
                raise StorageIntegrity("The witness has no indexed standing.")
            return EvidenceHit(row.identifier, row.withheld)

    async def claim_candidates(
        self, subjects: tuple[str, ...], predicate: str, known: datetime
    ) -> tuple[str, ...]:
        """Keep historical and non-final candidates so the gate can explain an unmet rule."""
        with self.scope.operation():
            query = select(history.c.identifier).where(
                history.c.tenant == self.scope.tenant,
                history.c.claim == claim_key(subjects, predicate),
                history.c.recorded_at <= micros(known),
            )
            return tuple(await self.scope.db.scalars(query.order_by(history.c.identifier)))

    async def witness_batch(self, after: str, limit: int) -> tuple[str, ...]:
        """Keyset pagination of this tenant's original witnesses during administrative catch-up."""
        with self.scope.operation():
            query = select(history.c.identifier).where(
                history.c.tenant == self.scope.tenant, history.c.identifier > after
            )
            return tuple(
                await self.scope.db.scalars(query.order_by(history.c.identifier).limit(limit))
            )

    async def entry_exists(self, kind: str, key: str, identifier: str) -> bool:
        with self.scope.operation():
            return (
                await self.scope.db.scalar(
                    select(records.c.identifier).filter_by(
                        tenant=self.scope.tenant, kind=kind, key=key, identifier=identifier
                    )
                )
                is not None
            )

    async def overlapping(
        self,
        subjects: tuple[str, ...] | None,
        predicate: str,
        start: datetime,
        end: datetime | None,
        known: datetime,
    ) -> tuple[str, ...]:
        with self.scope.operation():
            k = micros(known)
            query = select(history.c.identifier).where(
                history.c.tenant == self.scope.tenant,
                history.c.claim == claim_key(subjects, predicate)
                if subjects is not None
                else history.c.predicate == predicate,
                history.c.recorded_at <= k,
                or_(history.c.superseded_at.is_(None), k < history.c.superseded_at),
                or_(history.c.valid_until.is_(None), micros(start) < history.c.valid_until),
            )
            if end is not None:
                query = query.where(history.c.valid_from < micros(end))
            return tuple(await self.scope.db.scalars(query.order_by(history.c.identifier)))

    async def applicable(
        self, subjects: tuple[str, ...] | None, predicate: str, at: datetime, known: datetime
    ) -> tuple[EvidenceHit, ...]:
        with self.scope.operation():
            v, k = micros(at), micros(known)
            holds = and_(
                history.c.valid_from <= v,
                or_(history.c.valid_until.is_(None), v < history.c.valid_until),
                history.c.recorded_at <= k,
                or_(history.c.superseded_at.is_(None), k < history.c.superseded_at),
            )
            rows = await self.scope.db.execute(
                select(history.c.identifier, positions.c.withheld)
                .outerjoin(
                    positions,
                    and_(
                        positions.c.tenant == history.c.tenant,
                        positions.c.binding == history.c.binding,
                        positions.c.subject == history.c.object_id,
                    ),
                )
                .where(
                    history.c.tenant == self.scope.tenant,
                    history.c.claim == claim_key(subjects, predicate)
                    if subjects is not None
                    else history.c.predicate == predicate,
                    holds,
                )
                .order_by(history.c.identifier)
            )
            result = []
            for row in rows:
                if row.withheld is None:
                    raise StorageIntegrity(
                        "Indexed catalogue evidence has no committed consumer position."
                    )
                result.append(EvidenceHit(row.identifier, row.withheld))
            return tuple(result)
