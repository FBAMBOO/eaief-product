"""Record the loss of what knowledge rests on, and tell who relied on it, in one transaction.

Knowledge records its evidence, source object and source as parents. A writer that closes, erases
or revokes one of them, or reports it unreadable, calls `lose` in its own transaction. From that
commit (229.34, 245.4.5):

- packages holding the cause are invalid;
- a use of any item resting on the cause, at any depth, is refused;
- one notice names each task that relied on a directly resting item, and holds the task until it is
  re-evaluated, as the stop of an item does (229.31);
- each delivered answer that relied on such an item is flagged for review (229.32).

The items keep their state here. The governed pass moves each one with its own transition and
notice, and that notice reaches the levels above it. What was already told here is not told again
by the pass: the item's `knowledge-footing-told` row names the notice, and holds for the item's
revision at the loss.
"""

from dataclasses import asdict

from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.model import InvalidationNotice, JsonObject, KnowledgeItem
from eaief.model import KnowledgeState as State
from eaief.ports import SecurityUnit
from eaief.ports.knowledge_storage import KnowledgeData, knowledge_data
from eaief.services.context.invalidation import FOOTING, Reason, invalidate

from .flags import delivered, open_flag
from .notices import issue
from .records import Writer, ref

LIVE = (State.RAW, State.CANDIDATE, State.VERIFIED, State.ACCEPTED, State.ACTIVE)
TOLD = "knowledge-footing-told"


async def affected(unit: SecurityUnit, item: KnowledgeItem) -> tuple[Ref, ...]:
    """Every dependant recorded against any revision of the item, each once, in edge order.

    A use or a derived item records the exact revision it relied on. A later stop of the item
    starts from a later revision, so it resolves the item back to all its revisions.
    """
    data = await knowledge_data(unit)
    found: dict[Ref, None] = {}
    for revision in await (await unit.repository(KnowledgeItem)).history(item.id):
        for dependant in await data.dependants(ref(revision)):
            found.setdefault(dependant, None)
    return tuple(found)


def is_delivery(target: Ref) -> bool:
    return target.kind == "other_registered" and target.id.startswith("dlv_")


async def flag_deliveries(w: Writer, deliveries: tuple[Ref, ...], notice: Ref) -> None:
    if deliveries:
        sequence = await (await knowledge_data(w.unit)).position(notice)
        for delivery in deliveries:
            await open_flag(w, delivery, notice, sequence)


def grouped(targets: tuple[Ref, ...]) -> dict[str, tuple[Ref, ...]]:
    """Every revision of one item is applied together, once."""
    found: dict[str, list[Ref]] = {}
    for target in targets:
        found.setdefault(target.id, []).append(target)
    return {key: tuple(rows) for key, rows in found.items()}


async def stranded(data: KnowledgeData, revisions: tuple[Ref, ...]) -> bool:
    for revision in revisions:
        if await data.stranded(revision):
            return True
    return False


async def strand(w: Writer, cause: Ref, reason: Reason) -> tuple[KnowledgeItem, ...]:
    """Record the loss once and return the items in use, or replaced, that lose support by it.

    An unreadable report is recorded even when nothing rests on the cause yet: the evidence's own
    checks still pass, so the record is the only thing that refuses a later proposal, promotion or
    use citing it (245.4.5). Other losses are visible to those checks themselves.

    An item that had already lost support is left out: that loss told its dependants.
    """
    if cause.kind not in FOOTING:
        return ()
    data = await knowledge_data(w.unit)
    resting = grouped(await data.resting(cause.kind, cause.id))
    if reason != "unreadable" and not resting:
        return ()
    standing = {k: rows for k, rows in resting.items() if not await stranded(data, rows)}
    if await data.stop(cause) is None:
        return ()
    await (await w.unit.security()).put(
        "knowledge-footing", digest(asdict(cause)), JsonObject({"reason": reason})
    )
    repo = await w.unit.repository(KnowledgeItem)
    lost = []
    for key, revisions in standing.items():
        item = (await repo.history(key))[-1]
        if item.state in (*LIVE, State.SUPERSEDED) and await stranded(data, revisions):
            lost.append(item)
    return tuple(lost)


async def lose(w: Writer, cause: Ref, reason: Reason, *, always: bool = False) -> tuple[Ref, ...]:
    """Withdraw a cause: its packages, the knowledge resting on it, and who relied on that.

    Returns the packages invalidated now. A notice is issued when it has a task or delivery to
    name; `always` issues it for any loss (a deletion or a source quarantine).
    """
    packages = await invalidate(w.unit, w.ctx, cause, reason, w.policy.ids, w.now)
    told: dict[Ref, None] = {}
    relied = []
    for item in await strand(w, cause, reason):
        users = [d for d in await affected(w.unit, item) if d.kind == "task" or is_delivery(d)]
        if users:
            relied.append(item)
            told.update(dict.fromkeys(users))
    if not told and not always:
        return packages
    deliveries = tuple(d for d in told if is_delivery(d))
    flagged = tuple([d for d in deliveries if await delivered(w.unit, d)])
    notice = await issue(
        w.unit,
        w.ctx,
        w.policy.ids,
        w.now,
        ref(w.decision),
        cause,
        reason,
        (*packages, *told),
        operations={d: "flag" if d in flagged else "lineage" for d in deliveries},
        done=frozenset((*packages, *deliveries)),
    )
    state = await w.unit.security()
    for item in relied:
        await state.put(
            TOLD, item.id, JsonObject({"revision": item.revision, "notice": asdict(notice)})
        )
    await flag_deliveries(w, flagged, notice)
    return packages


async def told(unit: SecurityUnit, item: KnowledgeItem) -> frozenset[Ref]:
    """Who was told, at the loss itself, that this revision of the item lost its support."""
    row = await (await unit.security()).get(TOLD, item.id)
    if row is None or row.unpack()["revision"] != item.revision:
        return frozenset()
    named = row.unpack()["notice"]
    assert isinstance(named, dict)
    first = Ref(str(named["kind"]), str(named["id"]), 1, item.tenant)
    return frozenset((await (await unit.repository(InvalidationNotice)).get(first)).affected)
