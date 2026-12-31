"""The one read path for knowledge used by a task (229.24, 229.25).

A task never reads a knowledge row directly. It names a configured scope and series; the read
resolves the slot, then in one write transaction, under a fresh `knowledge.use` decision for the
exact revision, checks everything the item rests on and records the consumer as a dependant before
returning anything. Nothing is cached between reads: each use is answered by the store as it is at
that transaction, so a stop committed through any engine is seen by the next read of every engine.
Candidates, verified and accepted items never occupy a slot, so they are never returned here.

The check covers every item the revision rests on, through any number of derivation edges, from
the commit of a stop or a loss of footing, before any pass has run (245.4.5). The walk follows the
exact revisions each item names, to the roots, reading each once. `derivation_depth` bounds what
may be proposed; this walk is bounded only by a fixed ceiling, and a walk past it refuses. A chain
deeper than the configured bound, or an item of a class the rules no longer name, is refused.
"""

from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import Claim, JsonObject, KnowledgeItem
from eaief.model import KnowledgeState as State
from eaief.model.tasks import KnowledgeRefusal
from eaief.ports import Repository, SecurityUnit, transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.catalog.witnesses import BoundWitness, audience, in_span
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes

from .records import ref
from .reviews import KnowledgeRules, usable

# Levels of derivation a use walks before it refuses. Far above any configured bound (8 shipped).
CEILING = 64


class UseRefused(MissingRecord):
    """The item may not be used now. The site that refuses names the reason (249.6)."""

    def __init__(self, reason: KnowledgeRefusal, detail: str) -> None:
        super().__init__(detail)
        self.reason: KnowledgeRefusal = reason


@dataclass(frozen=True)
class Admitted:
    """The exact revision admitted for one consumer, with its claim and usable witnesses."""

    item: KnowledgeItem
    claim: Claim
    witnesses: tuple[BoundWitness, ...]


async def lineage(
    repo: Repository[KnowledgeItem], item: KnowledgeItem, rules: KnowledgeRules | None
) -> tuple[Ref, ...]:
    """Every revision the item rests on, each once, refusing any that is no longer in use.

    A superseded ancestor leaves a derived item of a `flag` class in use once its flag is open
    (231.4); until the pass applies the supersession notice, the outstanding effect on its child
    refuses the use. A cycle in recorded dependencies (corrupted data) and a walk past the ceiling
    refuse. With rules, a chain deeper than the configured bound or a class the rules no longer
    name refuses too: a reduced configuration fails closed.
    """
    depth: dict[Ref, int] = {}
    found: dict[Ref, KnowledgeItem] = {}

    async def walk(node: KnowledgeItem, path: frozenset[Ref]) -> int:
        if len(path) > CEILING:
            raise UseRefused("chain-too-deep", "Knowledge rests on a chain too deep to check.")
        deepest = 0
        for key in node.dependencies:
            if key in path:
                raise UseRefused("dependency-cycle", "Knowledge dependencies form a cycle.")
            if key not in depth:
                latest = (await repo.history(key.id))[-1]
                if latest.state not in (State.ACTIVE, State.SUPERSEDED):
                    raise UseRefused(
                        "dependency-stopped", "Knowledge rests on an item no longer in use."
                    )
                found[key] = await repo.get(key)
                depth[key] = await walk(found[key], path | {key})
            deepest = max(deepest, depth[key] + 1)
        return deepest

    levels = await walk(item, frozenset())
    if rules is not None:
        if levels > rules.derivation_depth:
            raise UseRefused(
                "chain-over-bound", "Knowledge rests on a chain deeper than the configured bound."
            )
        for node in (item, *found.values()):
            try:
                rules.rule(node.knowledge_class)
            except PolicyDenied:
                raise UseRefused(
                    "class-not-configured", "The knowledge class is no longer configured."
                ) from None
    return tuple(found)


async def unsettled(unit: SecurityUnit, keys: tuple[Ref, ...]) -> None:
    data = await knowledge_data(unit)
    for key in keys:
        if await data.outstanding(key):
            raise UseRefused(
                "notice-outstanding", "A notice against this knowledge is outstanding."
            )


async def unsupported(unit: SecurityUnit, keys: tuple[Ref, ...]) -> None:
    # Recorded loss of footing, including a loss the evidence check cannot see (unreadable).
    data = await knowledge_data(unit)
    for key in keys:
        if await data.stranded(key):
            raise UseRefused(
                "support-lost", "Support this knowledge rests on is no longer available."
            )


async def standing(unit: SecurityUnit, key: Ref) -> None:
    """Refuse an item while anything it rests on, at any depth, is stopped or pending a notice.

    The check each task gate (229.31) applies to every item the task relied on.
    """
    repo = await unit.repository(KnowledgeItem)
    item = await repo.get(key)
    keys = (key, *await lineage(repo, item, None))
    await unsettled(unit, keys)
    await unsupported(unit, keys)


async def admit(
    unit: SecurityUnit,
    ctx: RequestContext,
    epoch: str,
    slot: Ref,
    now: datetime,
    rules: KnowledgeRules | None = None,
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
        raise UseRefused("not-active", "Knowledge is not active.")
    if await data.active(item.scope, item.series) != slot:
        raise StorageConflict("Knowledge publication changed.")
    if item.valid_from is None or not in_span(item.valid_from, item.valid_until, now):
        raise UseRefused("not-in-force", "Knowledge is not in force.")
    keys = (slot, *await lineage(repo, item, rules))
    await unsettled(unit, keys)
    view = await audience(unit, ctx, epoch)
    try:
        witnesses = tuple([await usable(unit, view, key, now) for key in item.evidence])
    except MissingRecord as lost:
        raise UseRefused("evidence-unavailable", str(lost)) from None
    await unsupported(unit, keys)
    claim = await (await unit.repository(Claim)).get(item.claim)
    return Admitted(item, claim, witnesses)


class KnowledgeUse:
    """Serve active knowledge to a named consumer and record the use in the same commit."""

    def __init__(self, policy: Enforcement, rules: KnowledgeRules) -> None:
        self.policy = policy
        self.rules = rules

    async def use(
        self,
        ctx: RequestContext,
        consumer: Ref,
        scope: str,
        series: str,
        check: Callable[[SecurityUnit, Admitted], Awaitable[None]] | None = None,
    ) -> Admitted | None:
        """Admit the slot's revision, or None for an empty slot.

        `check` runs in the admitting transaction before the use is recorded; it may refuse.
        """
        async with transaction(self.policy.store, ctx, write=False) as unit:
            slot = await (await knowledge_data(unit)).active(scope, series)
        if slot is None:
            return None
        async with Writes(self.policy).authorised(ctx, "knowledge.use", slot, write=True) as (
            unit,
            decision,
        ):
            admitted = await admit(
                unit, ctx, decision.policy_epoch, slot, self.policy.clock.now(), self.rules
            )
            if check is not None:
                await check(unit, admitted)
            await (await knowledge_data(unit)).link({slot}, consumer)
            await self.policy.change_record(
                unit,
                ctx,
                decision,
                JsonObject({"use": asdict(ref(admitted.item)), "consumer": asdict(consumer)}),
            )
        return admitted
