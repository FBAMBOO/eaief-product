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
knowledge rests on, and tells the tasks and deliveries that relied on it (footing.lose). The pass
quarantines every live item resting on the cause, which in turn notifies what rests on those items.
An item that was replaced meanwhile passes the loss on to the live items resting on it. Each stop
is marked done with its effects, and the cursor advances only over stops that are all done, so a
failed one is read again.

Failures (245.4.5, 251.3). A stop, a notice, one target of a notice or a tenant that fails does not
hold back the others: the pass records the failure and goes on. The next tick tries again, and later
attempts wait `retry_seconds`, doubled each time up to `retry_limit_seconds`. A change of the active
policy or of the pass's own identity makes the attempt due at once. The failure is audited when its
code is new; a policy refusal has its audit entry already. A tick with nothing due writes nothing:
it looks for due work before it asks for authority, and every effect is authorised on its own.

Tasks (229.31). A task's effect is closed by the task itself when RUN-05 re-evaluates it; this pass
then records that progress on the notice, and closes the effect of a task that is final, which is
never reopened.

Deliveries (229.32) are flagged by the stop itself, and their effects are issued done.

`Tasks.serve` runs the pass in production, every `interval_seconds`.
"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from functools import partial

from pydantic import BaseModel, ConfigDict, Field

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, EAIEFError, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import InvalidationNotice, JsonObject, KnowledgeItem, Task
from eaief.model import KnowledgeState as State
from eaief.ports import SecurityUnit, transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import authority
from eaief.services.requirements.store import Writes
from eaief.services.task_knowledge import FINAL

from .flags import open_flag
from .footing import LIVE, affected, grouped, stranded, told
from .lifecycle import move
from .notices import progress
from .records import Writer, ref

ACTION = "knowledge.notice.apply"
HANDLED = ("knowledge",)
DONE = "knowledge-footing-done"
RETRY = "knowledge-pass-retry"


class NoticeSettings(BaseModel):
    """Configuration data for the pass: seconds between passes, page size and retry spacing."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    interval_seconds: float = Field(default=60, gt=0)
    page: int = Field(default=20, gt=0)
    retry_seconds: float = Field(default=60, gt=0)
    retry_limit_seconds: float = Field(default=86_400, gt=0)


@dataclass(frozen=True)
class Applied:
    """Targets changed per tenant, the error codes of attempts that failed, and attempts not due."""

    quarantined: dict[str, int]
    flagged: dict[str, int]
    failed: dict[str, list[str]]
    postponed: dict[str, int]


@dataclass(frozen=True)
class _Step:
    """One attempt, the key of its retry record and what its failure is recorded against."""

    key: str
    target: Ref
    run: Callable[[], Awaitable[None]]


async def carried(unit: SecurityUnit, item: KnowledgeItem) -> tuple[KnowledgeItem, ...]:
    """The items in use that rest on a replaced item, through any number of replaced items.

    A replaced item has no further stop of its own to give, so a loss below it is applied to what
    still rests on it (251.3, Q2). Each item found carries the loss on through its own notice.
    """
    repo = await unit.repository(KnowledgeItem)
    found: dict[str, KnowledgeItem] = {}
    seen, waiting = {item.id}, [item]
    while waiting:
        for key in await affected(unit, waiting.pop()):
            if key.kind != "knowledge" or key.id in seen:
                continue
            seen.add(key.id)
            latest = (await repo.history(key.id))[-1]
            if latest.state == State.SUPERSEDED:
                waiting.append(latest)
            elif latest.state in LIVE:
                found[key.id] = latest
    return tuple(found.values())


async def quarantine(w: Writer, item: KnowledgeItem, reason: str) -> int:
    """Quarantine the item, or, when it was replaced, every item in use that rests on it."""
    if item.state in LIVE:
        targets: tuple[KnowledgeItem, ...] = (item,)
    elif item.state == State.SUPERSEDED:
        targets = await carried(w.unit, item)
    else:
        targets = ()
    for target in targets:
        await move(w, target, State.QUARANTINED, reason, told=await told(w.unit, target))
    return len(targets)


class Propagation:
    """Apply pending knowledge effects and lost footing under each tenant's principal."""

    def __init__(
        self,
        policy: Enforcement,
        contexts: tuple[RequestContext, ...],
        settings: NoticeSettings | None = None,
    ) -> None:
        if not contexts or len({c.tenant for c in contexts}) != len(contexts):
            raise ConfigurationError("Configure one notice context per tenant.")
        self.policy = policy
        self.contexts = contexts
        self.settings = settings or NoticeSettings()

    def _request(self, ctx: RequestContext) -> RequestContext:
        return replace(ctx, request_id=self.policy.ids.new("req"))

    async def tick(self) -> Applied:
        applied = Applied({}, {}, {}, {})
        for ctx in self.contexts:
            applied.quarantined[ctx.tenant] = 0
            applied.flagged[ctx.tenant] = 0
            applied.postponed[ctx.tenant] = 0
            try:
                await self._tenant(ctx, applied)
            except EAIEFError as exc:
                applied.failed.setdefault(ctx.tenant, []).append(exc.code)
        return applied

    async def _tenant(self, ctx: RequestContext, applied: Applied) -> None:
        tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
        admit = _Step("tenant", tenant, partial(self._admit, ctx, tenant))
        admitted = False
        async with aclosing(self._due(ctx, applied)) as steps:
            async for step in steps:
                if not admitted:
                    async with transaction(self.policy.store, ctx, write=False) as unit:
                        ready = await self._ready(unit, ctx, admit.key, applied)
                    if not ready or not await self._attempt(ctx, admit, applied):
                        return
                    admitted = True
                await self._attempt(ctx, step, applied)

    async def _admit(self, ctx: RequestContext, tenant: Ref) -> None:
        """The pass may work for this tenant at all; earlier refusals no longer count."""
        async with Writes(self.policy).authorised(
            self._request(ctx), ACTION, tenant, write=False
        ) as (unit, _):
            row = await (await unit.security()).get(RETRY, "tenant")
        if row is not None and row.unpack()["attempts"] != 0:
            async with transaction(self.policy.store, ctx, write=True) as unit:
                cleared = {**row.unpack(), "code": None, "attempts": 0}
                await (await unit.security()).put(RETRY, "tenant", JsonObject(cleared))

    async def _attempt(self, ctx: RequestContext, step: _Step, applied: Applied) -> bool:
        try:
            await step.run()
        except EAIEFError as exc:
            applied.failed.setdefault(ctx.tenant, []).append(exc.code)
            await self._postpone(ctx, step, exc.code)
            return False
        return True

    async def _ready(
        self, unit: SecurityUnit, ctx: RequestContext, key: str, applied: Applied
    ) -> bool:
        """A failed attempt is due after its wait, or once the pass's authority has changed."""
        row = await (await unit.security()).get(RETRY, key)
        if row is None:
            return True
        stored = row.unpack()
        if (
            stored["attempts"] == 0
            or datetime.fromisoformat(str(stored["due"])) <= self.policy.clock.now()
            or stored["authority"] != await self._authority(unit, ctx)
        ):
            return True
        applied.postponed[ctx.tenant] += 1
        return False

    @staticmethod
    async def _authority(unit: SecurityUnit, ctx: RequestContext) -> str:
        current = await authority(unit, ctx)
        return digest([current.address, current.binding])

    async def _postpone(self, ctx: RequestContext, step: _Step, code: str) -> None:
        """Record the failure and when it is tried again. The retry record grants nothing, so it is
        kept also when policy refuses the pass itself; a failed recording leaves the attempt due."""
        try:
            async with transaction(self.policy.store, self._request(ctx), write=True) as unit:
                state = await unit.security()
                row = await state.get(RETRY, step.key)
                before = row.unpack() if row is not None else {}
                mark = await self._authority(unit, ctx)
                same = before.get("authority") == mark
                attempts = int(str(before["attempts"])) + 1 if same else 1
                wait = 0.0
                if attempts > 1:
                    wait = min(
                        self.settings.retry_seconds * 2 ** min(attempts - 2, 32),
                        self.settings.retry_limit_seconds,
                    )
                due = self.policy.clock.now() + timedelta(seconds=wait)
                await state.put(
                    RETRY,
                    step.key,
                    JsonObject(
                        {
                            "code": code,
                            "attempts": attempts,
                            "due": due.isoformat(),
                            "authority": mark,
                        }
                    ),
                )
            if code == PolicyDenied.code or before.get("code") == code:
                return
            async with Writes(self.policy).authorised(
                self._request(ctx), ACTION, step.target, write=True
            ) as (unit, decision):
                w = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
                await w.audit(JsonObject({"attempt": step.key, "failed": code}))
        except EAIEFError:
            return

    async def _due(self, ctx: RequestContext, applied: Applied) -> AsyncGenerator[_Step]:
        """Stops in order, then notices in order, a page at a time.

        A notice issued by a stop or by an earlier notice of this pass is at a later position, so
        the same pass reads it.
        """
        after: int | None = None
        while True:
            stops = []
            async with transaction(self.policy.store, ctx, write=False) as unit:
                state = await unit.security()
                if after is None:
                    after = await self._cursor(unit)
                batch = await (await knowledge_data(unit)).stops(after, self.settings.page)
                for sequence, cause in batch:
                    after, key = sequence, f"stop:{sequence}"
                    if await state.get(DONE, str(sequence)) is None and await self._ready(
                        unit, ctx, key, applied
                    ):
                        run = partial(self._stop, ctx, sequence, cause, applied)
                        stops.append(_Step(key, cause, run))
            for step in stops:
                yield step
            if not batch:
                break
        position = 0
        while True:
            notices = []
            async with transaction(self.policy.store, ctx, write=False) as unit:
                data = await knowledge_data(unit)
                pending = await data.pending(self.settings.page, position)
                for notice in pending:
                    position = await data.position(notice)
                    key = f"notice:{position}"
                    steps = await self._effects(unit, ctx, notice, position, applied)
                    if steps and await self._ready(unit, ctx, key, applied):
                        run = partial(self._apply, ctx, notice, steps, applied)
                        notices.append(_Step(key, notice, run))
            for step in notices:
                yield step
            if not pending:
                return

    async def _effects(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        notice: Ref,
        sequence: int,
        applied: Applied,
    ) -> tuple[_Step, ...]:
        """What the notice still names and can be done now, each item once with all its revisions."""
        current = await self._latest(unit, notice)
        todo = [e.target for e in current.effects or () if e.status != "done"]
        found = []
        for task in dict.fromkeys(t for t in todo if t.kind == "task"):
            if await self._closed(unit, task, sequence):
                run = partial(self._task, ctx, notice, sequence, task)
                found.append(_Step(f"notice:{sequence}:{task.id}", notice, run))
        for key, revisions in grouped(tuple(t for t in todo if t.kind in HANDLED)).items():
            run = partial(self._target, ctx, notice, sequence, key, revisions, applied)
            found.append(_Step(f"notice:{sequence}:{key}", revisions[-1], run))
        return tuple([step for step in found if await self._ready(unit, ctx, step.key, applied)])

    @staticmethod
    async def _closed(unit: SecurityUnit, task: Ref, sequence: int) -> bool:
        """The task is final, or re-evaluated itself. A target without a task record (another
        consumer kind's id) stays pending."""
        history = await (await unit.repository(Task)).history(task.id)
        if history and history[-1].state in FINAL:
            return True
        return await (await knowledge_data(unit)).settled(task, sequence)

    async def _apply(
        self, ctx: RequestContext, notice: Ref, steps: tuple[_Step, ...], applied: Applied
    ) -> None:
        """Each target in its own transaction, with the notice's progress."""
        async with Writes(self.policy).authorised(self._request(ctx), ACTION, notice, write=False):
            pass
        for step in steps:
            await self._attempt(ctx, step, applied)

    @staticmethod
    async def _cursor(unit: SecurityUnit) -> int:
        row = await (await unit.security()).get("knowledge-footing-cursor", "position")
        return int(str(row.unpack()["sequence"])) if row else 0

    async def _stop(self, ctx: RequestContext, sequence: int, cause: Ref, applied: Applied) -> None:
        applied.quarantined[ctx.tenant] += await self._stranded(ctx, sequence, cause)

    async def _stranded(self, ctx: RequestContext, sequence: int, cause: Ref) -> int:
        """Quarantine every live item resting on the cause, and mark the stop done with it."""
        async with Writes(self.policy).authorised(
            self._request(ctx), ACTION, cause, write=True
        ) as (unit, decision):
            state = await unit.security()
            cursor = await self._cursor(unit)
            if cursor >= sequence or await state.get(DONE, str(sequence)):
                return 0
            w = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
            stored = await state.get("knowledge-footing", digest(asdict(cause)))
            reason = str(stored.unpack()["reason"]) if stored else "unavailable"
            data = await knowledge_data(unit)
            count = 0
            for key, revisions in grouped(await data.resting(cause.kind, cause.id)).items():
                item = (await (await unit.repository(KnowledgeItem)).history(key))[-1]
                # An item resting only on revisions admitted after the stop keeps its footing.
                if await stranded(data, revisions):
                    detail = f"The {cause.kind} it rests on was {reason}."
                    count += await quarantine(w, item, detail)
            await state.put(DONE, str(sequence), JsonObject({"done": True}))
            while await state.get(DONE, str(cursor + 1)):
                cursor += 1
            await state.put(
                "knowledge-footing-cursor", "position", JsonObject({"sequence": cursor})
            )
            await w.audit(JsonObject({"footing": asdict(cause), "quarantined": count}))
            return count

    async def _task(self, ctx: RequestContext, notice: Ref, sequence: int, task: Ref) -> None:
        async with Writes(self.policy).authorised(
            self._request(ctx), ACTION, notice, write=True
        ) as (unit, decision):
            current = await self._latest(unit, notice)
            if all(e.status == "done" for e in current.effects or () if e.target == task):
                return
            if not await self._closed(unit, task, sequence):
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
        applied: Applied,
    ) -> None:
        flagged = quarantined = 0
        async with Writes(self.policy).authorised(
            self._request(ctx), ACTION, revisions[-1], write=True
        ) as (unit, decision):
            current = await self._latest(unit, notice)
            effects = {e.target: e for e in current.effects or () if e.target.id == key}
            todo = {r for r in revisions if effects[r].status != "done"}
            if not todo:
                return
            w = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
            item = (await (await unit.repository(KnowledgeItem)).history(key))[-1]
            operation = (
                "flag" if all(effects[r].operation == "flag" for r in todo) else "invalidate"
            )
            if operation == "invalidate":
                detail = f"An item it rests on was stopped: {current.reason}"
                quarantined = await quarantine(w, item, detail)
            elif item.state in LIVE:
                await open_flag(w, ref(item), ref(current), sequence)
                flagged = 1
            await progress(w, ref(current), sequence, todo)
        applied.quarantined[ctx.tenant] += quarantined
        applied.flagged[ctx.tenant] += flagged
