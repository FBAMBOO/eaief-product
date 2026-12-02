"""Indexed catalogue lookups inside the current tenant's transaction."""

import json
from datetime import datetime

from sqlalchemy import and_, func, insert, or_, select, update

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import StorageConflict, StorageIntegrity
from eaief.model import Evidence, JsonObject
from eaief.ports.catalogue_storage import EvidenceHit, PendingNotice, claim_key, micros

from .connection import Scope
from .outbox import read_event_row
from .schema import catalogue_indexes, outbox

bindings = catalogue_indexes["catalogue_bindings"]
positions = catalogue_indexes["catalogue_positions"]
history = catalogue_indexes["catalogue_evidence"]


class SQLCatalogueData:
    """Bind field declarations, verified notices and evidence indexes to one tenant connection."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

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

    async def applicable(
        self, subjects: tuple[str, ...], predicate: str, at: datetime, known: datetime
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
                    history.c.claim == claim_key(subjects, predicate),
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
