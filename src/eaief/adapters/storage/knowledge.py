"""Indexed publication, proof, notice and preservation projections under the tenant writer."""

from datetime import datetime

from sqlalchemy import func, insert, select, update

from eaief.kernel.canonical import digest
from eaief.kernel.errors import MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import Hold, InvalidationNotice, KnowledgeReview
from eaief.ports.knowledge_storage import LearningBatch

from .connection import Scope
from .schema import context_indexes, knowledge_indexes
from .workflow import ticks

slots = knowledge_indexes["knowledge_active"]
edges = knowledge_indexes["knowledge_dependencies"]
covers = knowledge_indexes["knowledge_hold_coverage"]
reviews = knowledge_indexes["knowledge_reviews"]
notices = knowledge_indexes["knowledge_notices"]
effects = knowledge_indexes["knowledge_effects"]
segments = knowledge_indexes["knowledge_preserved_segments"]
inbox = knowledge_indexes["knowledge_feedback"]
learning = knowledge_indexes["knowledge_learning"]
flags = knowledge_indexes["knowledge_flags"]
stops = knowledge_indexes["knowledge_stops"]
items = context_indexes["context_item_texts"]


class SQLKnowledgeData:
    """All changes participate in the issuing command's transaction."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.tenant = scope.tenant

    def _local(self, *refs: Ref) -> None:
        if any(r.tenant != self.tenant for r in refs):
            raise MissingRecord("Knowledge record unavailable.")

    async def active(self, scope: str, series: str) -> Ref | None:
        with self.scope.operation():
            row = (
                await self.scope.db.execute(
                    select(slots).filter_by(
                        tenant=self.tenant, scope_key=digest(scope), series_key=digest(series)
                    )
                )
            ).one_or_none()
            if row is None:
                return None
            if row.scope != scope or row.series != series:
                raise StorageIntegrity("Publication key mismatch.")
            return Ref("knowledge", row.item, row.item_revision, self.tenant) if row.item else None

    async def swap(self, scope: str, series: str, expected: Ref | None, target: Ref | None) -> None:
        if target:
            self._local(target)
        with self.scope.operation(write=True):
            if await self.active(scope, series) != expected:
                raise StorageConflict("Publication slot changed.")
            key = dict(tenant=self.tenant, scope_key=digest(scope), series_key=digest(series))
            values = dict(
                item=target.id if target else None,
                item_revision=target.revision if target else None,
            )
            result = await self.scope.db.execute(
                update(slots)
                .filter_by(
                    **key,
                    scope=scope,
                    series=series,
                    item=expected.id if expected else None,
                    item_revision=expected.revision if expected else None,
                )
                .values(**values)
            )
            if result.rowcount != 1:
                if expected:
                    raise StorageConflict("Publication slot changed.")
                await self.scope.db.execute(
                    insert(slots).values(**key, scope=scope, series=series, **values)
                )

    async def link(self, parents: set[Ref], child: Ref) -> None:
        """Record each edge once; a repeated use of the same revision adds nothing."""
        self._local(child, *parents)
        with self.scope.operation(write=True):
            target = dict(
                tenant=self.tenant,
                child_kind=child.kind,
                child_id=child.id,
                child_revision=child.revision,
            )
            known = {
                (r.parent_kind, r.parent_id, r.parent_revision)
                for r in await self.scope.db.execute(select(edges).filter_by(**target))
            }
            rows = [
                dict(
                    **target,
                    parent_kind=p.kind,
                    parent_id=p.id,
                    parent_revision=p.revision,
                )
                for p in sorted(parents, key=lambda r: (r.kind, r.id, r.revision))
                if (p.kind, p.id, p.revision) not in known
            ]
            if rows:
                await self.scope.db.execute(insert(edges), rows)

    async def dependants(self, parent: Ref) -> tuple[Ref, ...]:
        self._local(parent)
        with self.scope.operation():
            rows = await self.scope.db.execute(
                select(edges).filter_by(
                    tenant=self.tenant,
                    parent_kind=parent.kind,
                    parent_id=parent.id,
                    parent_revision=parent.revision,
                )
            )
            return tuple(Ref(r.child_kind, r.child_id, r.child_revision, self.tenant) for r in rows)

    async def record_review(self, vote: KnowledgeReview) -> None:
        self._local(vote.item)
        with self.scope.operation(write=True):
            await self.scope.db.execute(
                insert(reviews).values(
                    tenant=self.tenant,
                    item=vote.item.id,
                    item_revision=vote.item.revision,
                    content_digest=vote.content_digest,
                    destination=vote.destination.value,
                    reviewer=vote.reviewer,
                    proof=vote.id,
                )
            )

    async def votes(self, item: Ref, body: str, destination: str) -> tuple[Ref, ...]:
        self._local(item)
        with self.scope.operation():
            rows = await self.scope.db.scalars(
                select(reviews.c.proof)
                .filter_by(
                    tenant=self.tenant,
                    item=item.id,
                    item_revision=item.revision,
                    content_digest=body,
                    destination=destination,
                )
                .order_by(reviews.c.reviewer, reviews.c.proof)
            )
            return tuple(Ref("other_registered", key, 1, self.tenant) for key in rows)

    async def hold(self, record: Hold, targets: set[Ref]) -> None:
        self._local(*targets)
        with self.scope.operation(write=True):
            await self.scope.db.execute(
                insert(covers),
                [
                    dict(
                        tenant=self.tenant,
                        kind=kind,
                        identifier=key,
                        live=True,
                        hold_id=record.id,
                        hold_revision=record.revision,
                        expiry=ticks(record.expires_at) if record.expires_at else None,
                    )
                    for kind, key in {(r.kind, r.id) for r in targets}
                ],
            )

    async def holds(self, target: Ref, now: datetime) -> tuple[Ref, ...]:
        self._local(target)
        with self.scope.operation():
            result = await self.scope.db.execute(
                select(covers)
                .filter_by(tenant=self.tenant, kind=target.kind, identifier=target.id, live=True)
                .where(covers.c.expiry.is_(None) | (covers.c.expiry > ticks(now)))
            )
            return tuple(
                Ref("other_registered", r.hold_id, r.hold_revision, self.tenant) for r in result
            )

    async def expiring(self, now: datetime, limit: int) -> tuple[Ref, ...]:
        with self.scope.operation():
            rows = await self.scope.db.execute(
                select(covers)
                .filter_by(tenant=self.tenant, live=True)
                .where(covers.c.expiry <= ticks(now))
                .order_by(covers.c.expiry, covers.c.hold_id)
                .limit(limit)
            )
            return tuple(
                dict.fromkeys(
                    Ref("other_registered", r.hold_id, r.hold_revision, self.tenant) for r in rows
                )
            )

    async def preserve(self, obj: Ref, source: Ref) -> None:
        self._local(obj, source)
        with self.scope.operation(write=True):
            query = select(
                items.c.tenant,
                items.c.source_object,
                items.c.identifier,
                items.c.revision,
                items.c.position,
                items.c.body,
            ).filter_by(tenant=self.tenant, source_object=obj.id, erased=False)
            rows = [
                dict(
                    tenant=self.tenant,
                    source=source.id,
                    source_object=obj.id,
                    package=r.identifier,
                    revision=r.revision,
                    position=r.position,
                    body=r.body,
                )
                for r in await self.scope.db.execute(query)
            ]
            if rows:
                await self.scope.db.execute(insert(segments), rows)

    async def preserved(self, obj: Ref) -> tuple[bytes, ...]:
        self._local(obj)
        with self.scope.operation():
            return tuple(
                await self.scope.db.scalars(
                    select(segments.c.body)
                    .filter_by(tenant=self.tenant, source_object=obj.id)
                    .where(segments.c.body.is_not(None))
                    .order_by(segments.c.package, segments.c.revision, segments.c.position)
                )
            )

    async def end_hold(self, hold: Ref, now: datetime) -> int:
        self._local(hold)
        with self.scope.operation(write=True):
            match = dict(
                tenant=self.tenant, hold_id=hold.id, hold_revision=hold.revision, live=True
            )
            targets = (await self.scope.db.execute(select(covers).filter_by(**match))).all()
            if not targets:
                raise StorageConflict("Hold already ended.")
            await self.scope.db.execute(update(covers).filter_by(**match).values(live=False))
            removed = 0
            for row in targets:
                if row.kind not in ("information", "source"):
                    continue
                key = segments.c.source_object if row.kind == "information" else segments.c.source
                pairs = await self.scope.db.execute(
                    select(segments.c.source_object, segments.c.source)
                    .distinct()
                    .filter_by(tenant=self.tenant)
                    .where(key == row.identifier, segments.c.body.is_not(None))
                )
                for obj, source in pairs:
                    if not await self.holds(
                        Ref("information", obj, 1, self.tenant), now
                    ) and not await self.holds(Ref("source", source, 1, self.tenant), now):
                        result = await self.scope.db.execute(
                            update(segments)
                            .filter_by(tenant=self.tenant, source_object=obj)
                            .where(segments.c.body.is_not(None))
                            .values(body=None)
                        )
                        removed += result.rowcount
            return removed

    async def track(self, notice: InvalidationNotice, sequence: int) -> None:
        self._local(notice.cause, *notice.affected)
        with self.scope.operation(write=True):
            key = dict(tenant=self.tenant, sequence=sequence, notice=notice.id)
            values = dict(
                done=all(e.status == "done" for e in notice.effects or ()), revision=notice.revision
            )
            if notice.revision == 1:
                await self.scope.db.execute(insert(notices).values(**key, **values))
                rows = [
                    dict(
                        tenant=self.tenant,
                        sequence=sequence,
                        kind=e.target.kind,
                        identifier=e.target.id,
                        revision=e.target.revision,
                        operation=e.operation,
                        pending=e.status != "done",
                    )
                    for e in notice.effects or ()
                ]
                if rows:
                    await self.scope.db.execute(insert(effects), rows)
            else:
                result = await self.scope.db.execute(
                    update(notices).filter_by(**key, revision=notice.revision - 1).values(**values)
                )
                if result.rowcount != 1:
                    raise StorageConflict("Notice position changed.")
                for e in notice.effects or ():
                    if e.status == "done":
                        await self.scope.db.execute(
                            update(effects)
                            .filter_by(
                                tenant=self.tenant,
                                sequence=sequence,
                                kind=e.target.kind,
                                identifier=e.target.id,
                                revision=e.target.revision,
                            )
                            .values(pending=False)
                        )

    async def pending(self, limit: int, after: int = 0) -> tuple[Ref, ...]:
        with self.scope.operation():
            rows = await self.scope.db.execute(
                select(notices)
                .filter_by(tenant=self.tenant, done=False)
                .where(notices.c.sequence > after)
                .order_by(notices.c.sequence)
                .limit(limit)
            )
            return tuple(Ref("other_registered", r.notice, r.revision, self.tenant) for r in rows)

    async def outstanding(self, target: Ref) -> bool:
        """A notice not yet applied to any revision of the target."""
        self._local(target)
        with self.scope.operation():
            found = await self.scope.db.scalar(
                select(effects.c.sequence)
                .filter_by(tenant=self.tenant, kind=target.kind, identifier=target.id, pending=True)
                .limit(1)
            )
            return found is not None

    async def through(self, target: Ref) -> int | None:
        """The last notice position with an effect still pending on any revision of the target."""
        self._local(target)
        with self.scope.operation():
            found = await self.scope.db.scalar(
                select(func.max(effects.c.sequence)).filter_by(
                    tenant=self.tenant, kind=target.kind, identifier=target.id, pending=True
                )
            )
            return None if found is None else int(found)

    async def settle(self, target: Ref, through: int) -> int:
        """Close the target's pending effects up to a notice position; later notices stay open."""
        self._local(target)
        with self.scope.operation(write=True):
            result = await self.scope.db.execute(
                update(effects)
                .filter_by(tenant=self.tenant, kind=target.kind, identifier=target.id, pending=True)
                .where(effects.c.sequence <= through)
                .values(pending=False)
            )
            return int(result.rowcount)

    async def settled(self, target: Ref, sequence: int) -> bool:
        """Whether no effect of the notice at this position is pending on the target."""
        self._local(target)
        with self.scope.operation():
            found = await self.scope.db.scalar(
                select(effects.c.sequence)
                .filter_by(
                    tenant=self.tenant,
                    sequence=sequence,
                    kind=target.kind,
                    identifier=target.id,
                    pending=True,
                )
                .limit(1)
            )
            return found is None

    async def position(self, notice: Ref) -> int:
        """The audit position that a notice was issued at."""
        self._local(notice)
        with self.scope.operation():
            found = await self.scope.db.scalar(
                select(notices.c.sequence).filter_by(tenant=self.tenant, notice=notice.id)
            )
            if found is None:
                raise MissingRecord("Notice unavailable.")
            return int(found)

    async def flag(self, target: Ref, sequence: int, flag: Ref) -> None:
        """Open one review flag on the exact revision for the notice at that position."""
        self._local(target, flag)
        with self.scope.operation(write=True):
            await self.scope.db.execute(
                insert(flags).values(
                    tenant=self.tenant,
                    kind=target.kind,
                    identifier=target.id,
                    revision=target.revision,
                    sequence=sequence,
                    flag_id=flag.id,
                    opened=True,
                )
            )

    async def flagged(self, target: Ref) -> tuple[tuple[int, Ref], ...]:
        """Open flags on any revision of the target, by notice position."""
        self._local(target)
        with self.scope.operation():
            rows = await self.scope.db.execute(
                select(flags.c.sequence, flags.c.flag_id)
                .filter_by(tenant=self.tenant, kind=target.kind, identifier=target.id, opened=True)
                .order_by(flags.c.sequence)
            )
            return tuple(
                (r.sequence, Ref("other_registered", r.flag_id, 1, self.tenant)) for r in rows
            )

    async def marks(self, target: Ref) -> tuple[Ref, ...]:
        """Every flag, open or closed, on the exact revision of the target, by notice position."""
        self._local(target)
        with self.scope.operation():
            rows = await self.scope.db.scalars(
                select(flags.c.flag_id)
                .filter_by(
                    tenant=self.tenant,
                    kind=target.kind,
                    identifier=target.id,
                    revision=target.revision,
                )
                .order_by(flags.c.sequence)
            )
            return tuple(Ref("other_registered", key, 1, self.tenant) for key in rows)

    async def flags(self, opened: bool, after: str, limit: int) -> tuple[Ref, ...]:
        """One page of the tenant's flags with this status, in flag identifier order."""
        with self.scope.operation():
            rows = await self.scope.db.scalars(
                select(flags.c.flag_id)
                .filter_by(tenant=self.tenant, opened=opened)
                .where(flags.c.flag_id > after)
                .order_by(flags.c.flag_id)
                .limit(limit)
            )
            return tuple(Ref("other_registered", key, 1, self.tenant) for key in rows)

    async def close_flag(self, flag: Ref) -> None:
        """Close one open flag. A flag that is not open is a conflict."""
        self._local(flag)
        with self.scope.operation(write=True):
            done = await self.scope.db.execute(
                update(flags)
                .filter_by(tenant=self.tenant, flag_id=flag.id, opened=True)
                .values(opened=False)
            )
            if done.rowcount != 1:
                raise StorageConflict("The flag is not open.")

    async def relied(self, kind: str, identifier: str) -> tuple[Ref, ...]:
        """Knowledge revisions recorded as used by any revision of one consumer, each once."""
        with self.scope.operation():
            rows = await self.scope.db.execute(
                select(edges.c.parent_id, edges.c.parent_revision)
                .filter_by(
                    tenant=self.tenant,
                    child_kind=kind,
                    child_id=identifier,
                    parent_kind="knowledge",
                )
                .distinct()
                .order_by(edges.c.parent_id, edges.c.parent_revision)
            )
            return tuple(
                Ref("knowledge", r.parent_id, r.parent_revision, self.tenant) for r in rows
            )

    async def stop(self, cause: Ref) -> int | None:
        """Record lost support once, at the next stop position. A repeat returns None."""
        self._local(cause)
        key = dict(
            tenant=self.tenant, kind=cause.kind, identifier=cause.id, revision=cause.revision
        )
        with self.scope.operation(write=True):
            if await self.scope.db.scalar(select(stops.c.sequence).filter_by(**key)) is not None:
                return None
            last = await self.scope.db.scalar(
                select(func.max(stops.c.sequence)).filter_by(tenant=self.tenant)
            )
            sequence = int(last or 0) + 1
            await self.scope.db.execute(insert(stops).values(**key, sequence=sequence))
            return sequence

    async def stops(self, after: int, limit: int) -> tuple[tuple[int, Ref], ...]:
        with self.scope.operation():
            rows = await self.scope.db.execute(
                select(stops)
                .filter_by(tenant=self.tenant)
                .where(stops.c.sequence > after)
                .order_by(stops.c.sequence)
                .limit(limit)
            )
            return tuple(
                (r.sequence, Ref(r.kind, r.identifier, r.revision, self.tenant)) for r in rows
            )

    async def resting(self, kind: str, identifier: str) -> tuple[Ref, ...]:
        """Knowledge revisions recorded against any revision of one parent, in edge order."""
        with self.scope.operation():
            rows = await self.scope.db.execute(
                select(edges.c.child_id, edges.c.child_revision)
                .filter_by(
                    tenant=self.tenant,
                    parent_kind=kind,
                    parent_id=identifier,
                    child_kind="knowledge",
                )
                .order_by(edges.c.child_id, edges.c.child_revision)
            )
            return tuple(Ref("knowledge", r.child_id, r.child_revision, self.tenant) for r in rows)

    async def stranded(self, child: Ref) -> bool:
        """Whether support the exact revision rests on has been recorded as lost.

        A stop covers the parent's revisions up to the one it names: a revision admitted later at
        the same object, after a released quarantine, is not lost (245.4.6).
        """
        self._local(child)
        with self.scope.operation():
            found = await self.scope.db.scalar(
                select(stops.c.sequence)
                .join(
                    edges,
                    (edges.c.tenant == stops.c.tenant)
                    & (edges.c.parent_kind == stops.c.kind)
                    & (edges.c.parent_id == stops.c.identifier)
                    & (edges.c.parent_revision <= stops.c.revision),
                )
                .where(
                    stops.c.tenant == self.tenant,
                    edges.c.child_kind == child.kind,
                    edges.c.child_id == child.id,
                    edges.c.child_revision == child.revision,
                    stops.c.kind.in_(("evidence", "information", "source")),
                )
                .limit(1)
            )
            return found is not None

    async def receive(self, target: Ref, feedback: Ref) -> None:
        self._local(target, feedback)
        with self.scope.operation(write=True):
            await self.scope.db.execute(
                insert(inbox).values(
                    tenant=self.tenant,
                    kind=target.kind,
                    identifier=target.id,
                    revision=target.revision,
                    feedback=feedback.id,
                )
            )

    async def received(self, target: Ref) -> tuple[Ref, ...]:
        self._local(target)
        with self.scope.operation():
            rows = await self.scope.db.scalars(
                select(inbox.c.feedback)
                .filter_by(
                    tenant=self.tenant,
                    kind=target.kind,
                    identifier=target.id,
                    revision=target.revision,
                )
                .order_by(inbox.c.feedback)
            )
            return tuple(Ref("feedback", key, 1, self.tenant) for key in rows)

    async def addressed(self, kind: str, identifier: str) -> tuple[Ref, ...]:
        """Feedback on any revision of one target, in feedback order."""
        with self.scope.operation():
            rows = await self.scope.db.scalars(
                select(inbox.c.feedback)
                .filter_by(tenant=self.tenant, kind=kind, identifier=identifier)
                .order_by(inbox.c.feedback)
            )
            return tuple(Ref("feedback", key, 1, self.tenant) for key in rows)

    async def schedule(self, batch: LearningBatch) -> bool:
        """Add a batch once. A batch already present, done or not, is left as it is."""
        key = dict(tenant=self.tenant, run=batch.run, delivery=batch.delivery, batch=batch.batch)
        with self.scope.operation(write=True):
            if await self.scope.db.scalar(select(learning.c.done).filter_by(**key)) is not None:
                return False
            await self.scope.db.execute(insert(learning).values(**key, done=False))
            return True

    async def scheduled(self, delivery: str) -> str | None:
        """The run of a delivery whose learning was scheduled at completion, if any."""
        with self.scope.operation():
            run = await self.scope.db.scalar(
                select(learning.c.run).filter_by(
                    tenant=self.tenant, delivery=delivery, batch=delivery
                )
            )
            return None if run is None else str(run)

    async def due(self, limit: int) -> tuple[LearningBatch, ...]:
        with self.scope.operation():
            rows = await self.scope.db.execute(
                select(learning.c.run, learning.c.delivery, learning.c.batch)
                .filter_by(tenant=self.tenant, done=False)
                .order_by(learning.c.run, learning.c.delivery, learning.c.batch)
                .limit(limit)
            )
            return tuple(LearningBatch(r.run, r.delivery, r.batch) for r in rows)

    async def learned(self, batch: LearningBatch) -> None:
        with self.scope.operation(write=True):
            result = await self.scope.db.execute(
                update(learning)
                .filter_by(
                    tenant=self.tenant,
                    run=batch.run,
                    delivery=batch.delivery,
                    batch=batch.batch,
                    done=False,
                )
                .values(done=True)
            )
            if result.rowcount != 1:
                raise StorageConflict("Learning batch already done.")
