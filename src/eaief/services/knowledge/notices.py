"""Issue committed notice positions and append progress without changing their scope."""

from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import StorageConflict
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import InvalidationEffect, InvalidationNotice, JsonObject, PolicyAuditRecord
from eaief.ports import SecurityUnit
from eaief.ports.knowledge_storage import knowledge_data

from .records import Writer, ref


async def issue(
    unit: SecurityUnit,
    ctx: RequestContext,
    ids: IdGenerator,
    now: datetime,
    decision: Ref,
    cause: Ref,
    reason: str,
    affected: tuple[Ref, ...],
    *,
    applied: bool = False,
    operations: Mapping[Ref, str] | None = None,
    done: frozenset[Ref] = frozenset(),
) -> Ref:
    """The audit entry owns the position, including when there are no dependants.

    Each effect says what the pass does to its target: `invalidate` stops reliance (a derived
    item is quarantined), `flag` opens a review flag and leaves the target as it is. Targets in
    `done` were dealt with in the issuing transaction (a context package is invalidated there).
    """
    notice = InvalidationNotice(
        id=ids.new("inv"),
        tenant=ctx.tenant,
        revision=1,
        created_at=now,
        created_by=ctx.principal,
        cause=cause,
        reason=reason,
        affected=affected,
        effects=tuple(
            InvalidationEffect(
                target=r,
                operation=(operations or {}).get(r, "invalidate"),
                status="done" if applied or r in done else "pending",
            )
            for r in affected
        ),
    )
    await (await unit.repository(InvalidationNotice)).append(notice, 0)
    audit = await unit.audit()
    seq, previous = await audit.head()
    await audit.append(
        PolicyAuditRecord(
            id=ids.new("aud"),
            tenant=ctx.tenant,
            revision=1,
            created_at=now,
            created_by=ctx.principal,
            actor=ctx.principal,
            action="knowledge.notice.issued",
            resource=cause,
            outcome="committed",
            decision=decision,
            previous_digest=previous,
            details=JsonObject({"notice": asdict(ref(notice)), "reason": reason}),
        )
    )
    await (await knowledge_data(unit)).track(notice, seq + 1)
    return ref(notice)


async def progress(writer: Writer, current: Ref, sequence: int, completed: set[Ref]) -> Ref:
    prior = await (await writer.unit.repository(InvalidationNotice)).get(current)
    if not completed.issubset(prior.affected):
        raise StorageConflict("Progress exceeds notice scope.")
    effects = tuple(
        InvalidationEffect(
            target=e.target,
            operation=e.operation,
            status="done" if e.target in completed else e.status,
        )
        for e in prior.effects or ()
    )
    if effects == prior.effects:
        return current
    revision = InvalidationNotice(
        **writer.envelope("inv", prior),
        cause=prior.cause,
        reason=prior.reason,
        affected=prior.affected,
        effects=effects,
    )
    result = await writer.append(revision)
    await (await knowledge_data(writer.unit)).track(revision, sequence)
    await writer.audit(JsonObject({"progress": asdict(result)}))
    return result
