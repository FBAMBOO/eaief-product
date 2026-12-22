"""The one read path for knowledge used by a task (229.24, 229.25).

A task never reads a knowledge row directly. It names a configured scope and series; the read
resolves the slot, then in one write transaction, under a fresh `knowledge.use` decision for the
exact revision, checks everything the item rests on and records the consumer as a dependant before
returning anything. Nothing is cached between reads: each use is answered by the store as it is at
that transaction, so a stop committed through any engine is seen by the next read of every engine.
Candidates, verified and accepted items never occupy a slot, so they are never returned here.
"""

from dataclasses import asdict, dataclass
from datetime import datetime

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import Claim, JsonObject, KnowledgeItem
from eaief.model import KnowledgeState as State
from eaief.ports import SecurityUnit, transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.catalog.witnesses import BoundWitness, audience, in_span
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes

from .records import ref
from .reviews import usable


@dataclass(frozen=True)
class Admitted:
    """The exact revision admitted for one consumer, with its claim and usable witnesses."""

    item: KnowledgeItem
    claim: Claim
    witnesses: tuple[BoundWitness, ...]


async def admit(
    unit: SecurityUnit, ctx: RequestContext, epoch: str, slot: Ref, now: datetime
) -> Admitted:
    """Check, inside the caller's transaction, that the slot's revision may be used now."""
    data = await knowledge_data(unit)
    repo = await unit.repository(KnowledgeItem)
    item = await repo.get(slot)
    if (
        (await repo.history(slot.id))[-1] != item
        or item.state != State.ACTIVE
        or not item.scope
        or not item.series
    ):
        raise MissingRecord("Knowledge is not active.")
    if await data.active(item.scope, item.series) != slot:
        raise StorageConflict("Knowledge publication changed.")
    if item.valid_from is None or not in_span(item.valid_from, item.valid_until, now):
        raise MissingRecord("Knowledge is not in force.")
    for parent in item.dependencies:
        # A superseded parent leaves a derived item of a `flag` class in use once its flag is
        # open (231.4). Until the pass applies the supersession notice, the outstanding effect
        # on this item refuses it; under a `quarantine` class the pass then stops it.
        latest = (await repo.history(parent.id))[-1]
        if latest.state not in (State.ACTIVE, State.SUPERSEDED):
            raise MissingRecord("Knowledge rests on an item no longer in use.")
    for key in (slot, *item.dependencies):
        if await data.outstanding(key):
            raise MissingRecord("A notice against this knowledge is outstanding.")
    view = await audience(unit, ctx, epoch)
    witnesses = tuple([await usable(unit, view, key, now) for key in item.evidence])
    # Recorded loss of footing, including a loss the evidence check cannot see (unreadable).
    for key in (slot, *item.dependencies):
        if await data.stranded(key):
            raise MissingRecord("Support this knowledge rests on is no longer available.")
    claim = await (await unit.repository(Claim)).get(item.claim)
    return Admitted(item, claim, witnesses)


class KnowledgeUse:
    """Serve active knowledge to a named consumer and record the use in the same commit."""

    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    async def use(
        self, ctx: RequestContext, consumer: Ref, scope: str, series: str
    ) -> Admitted | None:
        async with transaction(self.policy.store, ctx, write=False) as unit:
            slot = await (await knowledge_data(unit)).active(scope, series)
        if slot is None:
            return None
        async with Writes(self.policy).authorised(ctx, "knowledge.use", slot, write=True) as (
            unit,
            decision,
        ):
            admitted = await admit(unit, ctx, decision.policy_epoch, slot, self.policy.clock.now())
            await (await knowledge_data(unit)).link({slot}, consumer)
            await self.policy.change_record(
                unit,
                ctx,
                decision,
                JsonObject({"use": asdict(ref(admitted.item)), "consumer": asdict(consumer)}),
            )
        return admitted
