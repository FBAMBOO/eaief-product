"""Review flags on what relied on a stopped item: opened with the stop, listed and closed (229.32).

A flag names one exact target and the notice that opened it. Opening it changes nothing on the
target: a flagged delivery keeps its raw and delivered answers, its disposition and its original
review. Closing it records an outcome by an authorised reviewer and changes nothing else: the
item stays stopped, and no other flag or notice is cleared. A flag carries no right to read what
it names; a reader of the target still needs the target's own permission.
"""

from dataclasses import asdict

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import CloseKnowledgeFlag, JsonObject, KnowledgeFlag, ReviewDecision, Task
from eaief.ports import SecurityUnit
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes

from .records import Writer, execute, ref

STATUSES = {"open": True, "closed": False}
DELIVERED = ("released", "qualified")


async def open_flag(w: Writer, target: Ref, notice: Ref, sequence: int) -> Ref:
    """One open flag on the exact target for the notice at that position, audited."""
    data = await knowledge_data(w.unit)
    if any(position == sequence for position, _ in await data.flagged(target)):
        raise StorageConflict("The flag for this notice is already open.")
    flag = KnowledgeFlag(**w.envelope("kfl"), target=target, notice=notice, status="open")
    key = await w.append(flag)
    await data.flag(target, sequence, key)
    await w.audit(
        JsonObject({"flag": asdict(key), "target": asdict(target), "notice": asdict(notice)})
    )
    return key


async def delivered(unit: SecurityUnit, delivery: Ref) -> bool:
    """A released or qualified delivery, or an escalation a reviewer released.

    A withheld result, or an escalation nobody released, was never delivered: it keeps its lineage
    to the item and its read guards, and is not flagged.
    """
    row = await (await delivery_data(unit)).get(delivery)
    if row.disposition in DELIVERED:
        return True
    if row.disposition != "escalated":
        return False
    history = await (await unit.repository(Task)).history(row.task.id)
    reviewed = [t.review for t in history if t.outcome == "released_by_review" and t.review]
    for decision in reviewed:
        found = await (await unit.repository(ReviewDecision)).get(decision)
        if found.decision == "release" and found.delivery == delivery:
            return True
    return False


async def latest(unit: SecurityUnit, flag: Ref) -> KnowledgeFlag:
    rows = await (await unit.repository(KnowledgeFlag)).history(flag.id)
    if not rows:
        raise StorageConflict("Unknown flag.")
    return rows[-1]


class KnowledgeFlags:
    """List a tenant's flags by status and close one with a recorded outcome."""

    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    async def list(
        self, ctx: RequestContext, status: str, *, after: str = "", limit: int = 100
    ) -> tuple[KnowledgeFlag, ...]:
        """The current revision of each flag with this status, under the reviewer's policy now."""
        if status not in STATUSES or type(limit) is not int or limit <= 0:
            raise InvalidValue("Ask for open or closed flags with a positive limit.")
        tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
        async with Writes(self.policy).authorised(
            ctx, "knowledge.flag.list", tenant, write=False
        ) as (unit, _):
            keys = await (await knowledge_data(unit)).flags(STATUSES[status], after, limit)
            return tuple([await latest(unit, key) for key in keys])

    async def close(self, ctx: RequestContext, command: CloseKnowledgeFlag) -> Ref:
        """Close the flag at the revision the reviewer saw. A replay returns the same receipt."""

        async def apply(w: Writer) -> Ref:
            prior = await latest(w.unit, command.flag)
            if ref(prior) != command.flag or prior.status != "open":
                raise StorageConflict("The flag changed.")
            closed = await w.append(
                KnowledgeFlag(
                    **w.envelope("kfl", prior),
                    target=prior.target,
                    notice=prior.notice,
                    status="closed",
                    outcome=command.outcome,
                )
            )
            await (await knowledge_data(w.unit)).close_flag(closed)
            await w.audit(
                JsonObject(
                    {
                        "closed": asdict(closed),
                        "target": asdict(prior.target),
                        "notice": asdict(prior.notice),
                        "outcome": command.outcome,
                    }
                )
            )
            return closed

        return await execute(self.policy, ctx, "knowledge.flag.close", command.flag, command, apply)
