"""Ordered transaction-local events and their at-least-once dispatcher."""

from sqlalchemy import RowMapping, and_, func, insert, select, update

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import Event
from eaief.ports import EventSink, Outbox, OutboxClaim, Store, transaction

from .connection import Scope
from .coordination import FencedLeases
from .records import decode, wire
from .schema import outbox


def read_event_row(scope: Scope, row: RowMapping) -> Event:
    """Verify the immutable envelope and stream identity for every outbox consumer."""
    event = decode(Event, row["wire"], scope)
    if (event.id, event.subject, event.digest) != (
        row["event_id"],
        row["subject"],
        row["digest"],
    ):
        raise StorageIntegrity("Stored event identity or digest mismatch.")
    if row["wire_digest"] != digest(event.model_dump(mode="json", by_alias=True)):
        raise StorageIntegrity("The stored event envelope failed verification.")
    return event


class EventQueue(Outbox):
    """Allocate sequence numbers under the writer lock and expose only each stream's head."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.leases = FencedLeases(scope, "outbox")
        self.visible = outbox.c.tenant == scope.tenant

    async def append(self, event: Event) -> None:
        with self.scope.operation(write=True):
            if event.tenant != self.scope.tenant:
                raise InvalidValue("Event outside the active tenant.")
            raw = wire(event)
            decode(Event, raw, self.scope)
            previous = await self.scope.db.scalar(
                select(func.max(outbox.c.sequence)).where(
                    self.visible, outbox.c.subject == event.subject
                )
            )
            await self.scope.db.execute(
                insert(outbox).values(
                    tenant=self.scope.tenant,
                    subject=event.subject,
                    sequence=(previous or 0) + 1,
                    event_id=event.id,
                    digest=event.digest,
                    wire_digest=digest(event.model_dump(mode="json", by_alias=True)),
                    wire=raw,
                    delivered=False,
                )
            )

    async def claim(self, holder: str, ttl_seconds: int) -> OutboxClaim | None:
        with self.scope.operation(write=True):
            if not holder.strip() or type(ttl_seconds) is not int or ttl_seconds <= 0:
                raise InvalidValue("A claim requires a holder and a positive duration.")
            heads = (
                select(outbox.c.subject, func.min(outbox.c.sequence).label("first"))
                .where(self.visible, outbox.c.delivered.is_(False))
                .group_by(outbox.c.subject)
                .subquery()
            )
            query = (
                select(outbox.c.subject, outbox.c.sequence, outbox.c.event_id)
                .join(
                    heads,
                    and_(heads.c.subject == outbox.c.subject, heads.c.first == outbox.c.sequence),
                )
                .where(self.visible)
                .order_by(outbox.c.subject)
            )
            for row in (await self.scope.db.execute(query)).mappings():
                resource = Ref("other_registered", row["subject"], 1, self.scope.tenant)
                if await self.leases.current(resource) is None:
                    lease = await self.leases.acquire(resource, holder, ttl_seconds)
                    return OutboxClaim(row["event_id"], row["sequence"], lease)
            return None

    async def read(self, claim: OutboxClaim) -> Event:
        with self.scope.operation():
            resource = claim.lease.resource
            if resource.kind != "other_registered" or resource.revision != 1:
                raise StorageConflict("The lease does not identify an outbox stream.")
            await self.leases.require(claim.lease)
            query = (
                select(outbox)
                .where(
                    self.visible,
                    outbox.c.subject == claim.lease.resource.id,
                    outbox.c.delivered.is_(False),
                )
                .order_by(outbox.c.sequence)
                .limit(1)
            )
            row = (await self.scope.db.execute(query)).mappings().one_or_none()
            if row is None or (row["event_id"], row["sequence"]) != (
                claim.event_id,
                claim.sequence,
            ):
                raise StorageConflict("The claim does not identify the stream head.")
            return read_event_row(self.scope, row)

    async def acknowledge(self, claim: OutboxClaim) -> None:
        with self.scope.operation(write=True):
            await self.read(claim)
            await self.scope.db.execute(
                update(outbox)
                .where(
                    self.visible,
                    outbox.c.subject == claim.lease.resource.id,
                    outbox.c.sequence == claim.sequence,
                    outbox.c.event_id == claim.event_id,
                )
                .values(delivered=True)
            )
            await self.leases.release(claim.lease)


async def dispatch_one(
    store: Store, context: RequestContext, sink: EventSink, holder: str, ttl_seconds: int
) -> bool:
    """Publish one fenced head. An interrupted publication remains eligible for replay."""
    async with transaction(store, context) as unit:
        claim = await (await unit.outbox()).claim(holder, ttl_seconds)
    if claim is None:
        return False
    # Holding the writer lock across publication prevents a second dispatcher from overtaking
    # this stream if its fence expires while the sink is acknowledging a delivery.
    async with transaction(store, context) as unit:
        queue = await unit.outbox()
        event = await queue.read(claim)
        await sink.publish(context, event)
        await queue.acknowledge(claim)
    return True
