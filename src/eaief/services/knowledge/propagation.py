"""Apply invalidation notices to derived knowledge and quarantine items that lost their footing.

A stop commits its notice, and the refusal of every later use, in the transaction that changes the
state. This pass then does the work the notice names, under the configured principal of each
tenant, one target per transaction: the effect, its audit entry and the notice's progress commit
together, so a pass stopped at any point resumes without repeating an effect (229.35).

Derived items (229.33). The pass reads notices in issue order. Quarantining a derived item writes
its own transition and its own notice, at a later position, so the same pass reaches the next
level: the walk is breadth first through notice positions. A target that is already stopped is
marked done without a change; that is the visited set, and it ends a cycle that corrupted data
might contain. Nothing here is bounded by depth, so a lowered bound truncates nothing.

Lost footing (229.34). The source and catalogue invalidation records a stop for each cause that
knowledge rests on. The pass quarantines every live item resting on it, which in turn notifies
what rests on those items. A cause that fails is recorded and retried on later ticks; the pass
goes on with the stops after it (245.4.5). Each stop is marked done with its effects, and the
cursor advances only over stops that are all done, so a failed one is read again.

Tasks (229.31). A task's effect is closed by the task itself when RUN-05 re-evaluates it; this pass
then records that progress on the notice, and closes the effect of a task that is final, which is
never reopened.

Deliveries (229.32) are flagged by the stop itself, and their effects are issued done.
"""

from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, EAIEFError
from eaief.kernel.refs import Ref
from eaief.model import InvalidationNotice, JsonObject, KnowledgeItem, Task
from eaief.model import KnowledgeState as State
from eaief.ports import SecurityUnit
from eaief.ports.knowledge_storage import KnowledgeData, knowledge_data
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes
from eaief.services.task_knowledge import FINAL

from .flags import open_flag
from .lifecycle import move
from .notices import progress
from .records import Writer, ref
from .reviews import KnowledgeRules

ACTION = "knowledge.notice.apply"
LIVE = (State.RAW, State.CANDIDATE, State.VERIFIED, State.ACCEPTED, State.ACTIVE)
HANDLED = ("knowledge",)


@dataclass(frozen=True)
class Applied:
    """Targets changed per tenant, and the error codes of targets that failed."""

    quarantined: dict[str, int]
    flagged: dict[str, int]
    failed: dict[str, list[str]]


def grouped(targets: Iterable[Ref]) -> dict[str, tuple[Ref, ...]]:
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


class Propagation:
    """Apply pending knowledge effects and lost footing under each tenant's principal."""

    def __init__(
        self,
        policy: Enforcement,
        rules: KnowledgeRules,
        contexts: tuple[RequestContext, ...],
        *,
        page: int = 20,
    ) -> None:
        if not contexts or len({c.tenant for c in contexts}) != len(contexts) or page <= 0:
            raise ConfigurationError("Configure one notice context per tenant.")
        self.policy = policy
        self.rules = rules
        self.contexts = contexts
        self.page = page

    def _request(self, ctx: RequestContext) -> RequestContext:
        return replace(ctx, request_id=self.policy.ids.new("req"))

    async def tick(self) -> Applied:
        applied = Applied({}, {}, {})
        for ctx in self.contexts:
            applied.quarantined[ctx.tenant] = 0
            applied.flagged[ctx.tenant] = 0
            await self._footing(ctx, applied)
            await self._notices(ctx, applied)
        return applied

    async def _footing(self, ctx: RequestContext, applied: Applied) -> None:
        tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
        after: int | None = None
        while True:
            async with Writes(self.policy).authorised(
                self._request(ctx), ACTION, tenant, write=False
            ) as (unit, _):
                if after is None:
                    after = await self._cursor(unit)
                batch = await (await knowledge_data(unit)).stops(after, self.page)
            if not batch:
                return
            for sequence, cause in batch:
                after = sequence
                try:
                    applied.quarantined[ctx.tenant] += await self._stranded(ctx, sequence, cause)
                except EAIEFError as exc:
                    applied.failed.setdefault(ctx.tenant, []).append(exc.code)
                    await self._failed(ctx, sequence, cause, exc.code)

    @staticmethod
    async def _cursor(unit: SecurityUnit) -> int:
        row = await (await unit.security()).get("knowledge-footing-cursor", "position")
        return int(str(row.unpack()["sequence"])) if row else 0

    async def _failed(self, ctx: RequestContext, sequence: int, cause: Ref, code: str) -> None:
        """Record the failure with an audit entry; the stop stays open and is retried."""
        async with Writes(self.policy).authorised(
            self._request(ctx), ACTION, cause, write=True
        ) as (unit, decision):
            w = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
            await (await unit.security()).put(
                "knowledge-footing-failed", str(sequence), JsonObject({"code": code})
            )
            await w.audit(JsonObject({"footing": asdict(cause), "failed": code}))

    async def _stranded(self, ctx: RequestContext, sequence: int, cause: Ref) -> int:
        """Quarantine every live item resting on the cause, and mark the stop done with it."""
        async with Writes(self.policy).authorised(
            self._request(ctx), ACTION, cause, write=True
        ) as (unit, decision):
            state = await unit.security()
            cursor = await self._cursor(unit)
            if cursor >= sequence or await state.get("knowledge-footing-done", str(sequence)):
                return 0
            w = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
            stored = await state.get("knowledge-footing", digest(asdict(cause)))
            reason = str(stored.unpack()["reason"]) if stored else "unavailable"
            data = await knowledge_data(unit)
            count = 0
            for key, revisions in grouped(await data.resting(cause.kind, cause.id)).items():
                item = (await (await unit.repository(KnowledgeItem)).history(key))[-1]
                # An item resting only on revisions admitted after the stop keeps its footing.
                if item.state in LIVE and await stranded(data, revisions):
                    await move(
                        w,
                        item,
                        State.QUARANTINED,
                        f"The {cause.kind} it rests on was {reason}.",
                    )
                    count += 1
            await state.put("knowledge-footing-done", str(sequence), JsonObject({"done": True}))
            while await state.get("knowledge-footing-done", str(cursor + 1)):
                cursor += 1
            await state.put(
                "knowledge-footing-cursor", "position", JsonObject({"sequence": cursor})
            )
            await w.audit(JsonObject({"footing": asdict(cause), "quarantined": count}))
            return count

    async def _notices(self, ctx: RequestContext, applied: Applied) -> None:
        tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
        after = 0
        while True:
            async with Writes(self.policy).authorised(
                self._request(ctx), ACTION, tenant, write=False
            ) as (unit, _):
                data = await knowledge_data(unit)
                batch = await data.pending(self.page, after)
                positions = [await data.position(n) for n in batch]
            if not batch:
                return
            for notice, sequence in zip(batch, positions, strict=True):
                after = sequence
                try:
                    await self._apply(ctx, notice, sequence, applied)
                except EAIEFError as exc:
                    applied.failed.setdefault(ctx.tenant, []).append(exc.code)

    async def _apply(
        self, ctx: RequestContext, notice: Ref, sequence: int, applied: Applied
    ) -> None:
        """Each item named by the notice in its own transaction, with the notice's progress."""
        async with Writes(self.policy).authorised(
            self._request(ctx), ACTION, notice, write=False
        ) as (unit, _):
            current = await self._latest(unit, notice)
        targets = [
            e.target
            for e in current.effects or ()
            if e.status != "done" and e.target.kind in HANDLED
        ]
        for task in {e.target for e in current.effects or () if e.status != "done"}:
            if task.kind == "task":
                await self._task(ctx, notice, sequence, task)
        for key, revisions in grouped(targets).items():
            outcome = await self._target(ctx, notice, sequence, key, revisions)
            if outcome == "quarantined":
                applied.quarantined[ctx.tenant] += 1
            elif outcome == "flagged":
                applied.flagged[ctx.tenant] += 1

    async def _task(self, ctx: RequestContext, notice: Ref, sequence: int, task: Ref) -> None:
        async with Writes(self.policy).authorised(
            self._request(ctx), ACTION, notice, write=True
        ) as (unit, decision):
            current = await self._latest(unit, notice)
            if all(e.status == "done" for e in current.effects or () if e.target == task):
                return
            # A target without a task record (another consumer kind's id) stays pending.
            history = await (await unit.repository(Task)).history(task.id)
            final = bool(history) and history[-1].state in FINAL
            if not final and not await (await knowledge_data(unit)).settled(task, sequence):
                return
            w = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
            await progress(w, ref(current), sequence, {task})

    @staticmethod
    async def _latest(unit: SecurityUnit, notice: Ref) -> InvalidationNotice:
        repo = await unit.repository(InvalidationNotice)
        return (await repo.history(notice.id))[-1]

    async def _target(
        self,
        ctx: RequestContext,
        notice: Ref,
        sequence: int,
        key: str,
        revisions: tuple[Ref, ...],
    ) -> str | None:
        async with Writes(self.policy).authorised(
            self._request(ctx), ACTION, revisions[-1], write=True
        ) as (unit, decision):
            current = await self._latest(unit, notice)
            effects = {e.target: e for e in current.effects or () if e.target.id == key}
            todo = {r for r in revisions if effects[r].status != "done"}
            if not todo:
                return None
            w = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
            item = (await (await unit.repository(KnowledgeItem)).history(key))[-1]
            operation = (
                "flag" if all(effects[r].operation == "flag" for r in todo) else "invalidate"
            )
            outcome: str | None = None
            if item.state in LIVE:
                if operation == "flag":
                    await open_flag(w, ref(item), ref(current), sequence)
                    outcome = "flagged"
                else:
                    await move(
                        w,
                        item,
                        State.QUARANTINED,
                        f"An item it rests on was stopped: {current.reason}",
                    )
                    outcome = "quarantined"
            await progress(w, ref(current), sequence, todo)
            return outcome
