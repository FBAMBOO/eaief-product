"""RUN-21 learning: a batch scheduled by the terminal step and a governed worker that takes it in.

The terminal step of a run writes the batch in its own transaction and does nothing else for
learning. The worker runs later under the configured learning principal: it reads the feedback
on the delivery and its task, proposes a candidate through the sole lifecycle writer for each
feedback item that the configured rule pairs with a verified claim of the same delivery, and
records a LearnRecord. Evaluation is deferred to WP-18. With the default (empty) rule nothing is
proposed. A failure is recorded and the batch stays due; nothing in the task, its reviews, its
assessments or its delivered result is written by the worker.
"""

from dataclasses import dataclass, replace

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, EAIEFError, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    Claim,
    ClaimAssessment,
    Delivery,
    Feedback,
    JsonObject,
    LearnRecord,
    ProposeKnowledge,
    Task,
    Validation,
    Value,
)
from eaief.model.base import Text
from eaief.ports import SecurityUnit
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import LearningBatch, knowledge_data
from eaief.ports.workflow import Advance, Publish, Step
from eaief.services.catalog.witnesses import audience
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes

from .lifecycle import Knowledge
from .reviews import usable

DEFERRED = "deferred to WP-18"
RELEASED = ("released", "qualified")


def scheduling(publish: Publish) -> Publish:
    """Schedule one learning batch for a delivered terminal outcome, in the terminal write."""

    async def write(step: Step) -> Advance:
        result = await publish(step)
        if result.outcome is not None and result.delivery is not None:
            batch = LearningBatch(step.run.id, result.delivery.id, result.delivery.id)
            await (await knowledge_data(step.unit)).schedule(batch)
        return result

    return write


async def late(unit: SecurityUnit, target: Ref, feedback: Ref) -> None:
    """Feedback on a run whose learning was already scheduled gets a batch of its own."""
    if target.kind == "task":
        rows = await (await unit.repository(Task)).history(target.id)
        delivery = rows[-1].delivery.id if rows and rows[-1].delivery else None
    else:
        delivery = target.id
    if delivery is None:
        return
    data = await knowledge_data(unit)
    run = await data.scheduled(delivery)
    if run is not None:
        await data.schedule(LearningBatch(run, delivery, feedback.id))


class LearningRules(Value):
    """Configuration data. Empty allowlists, the default, propose nothing."""

    categories: tuple[Text, ...] = ()
    predicates: tuple[Text, ...] = ()
    version: Text = "1"
    knowledge_class: Text | None = None


@dataclass(frozen=True)
class Match:
    feedback: Ref
    claim: Ref
    witnesses: tuple[Ref, ...]


@dataclass(frozen=True)
class LearnPass:
    """Batches recorded per tenant, and the error codes of batches that failed."""

    learned: dict[str, int]
    failed: dict[str, list[str]]


def delivery_ref(batch: LearningBatch, tenant: str) -> Ref:
    return Ref("other_registered", batch.delivery, 1, tenant)


class Learning:
    """Take in due batches under each tenant's learning principal."""

    def __init__(
        self,
        policy: Enforcement,
        knowledge: Knowledge,
        rules: LearningRules,
        contexts: tuple[RequestContext, ...],
        *,
        page: int = 20,
    ) -> None:
        if not contexts or len({c.tenant for c in contexts}) != len(contexts) or page <= 0:
            raise ConfigurationError("Configure one learning context per tenant.")
        self.policy = policy
        self.knowledge = knowledge
        self.rules = rules
        self.contexts = contexts
        self.page = page

    def _request(self, ctx: RequestContext) -> RequestContext:
        return replace(ctx, request_id=self.policy.ids.new("req"))

    async def tick(self) -> LearnPass:
        learned: dict[str, int] = {}
        failed: dict[str, list[str]] = {}
        for ctx in self.contexts:
            learned[ctx.tenant] = 0
            tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
            async with Writes(self.policy).authorised(
                self._request(ctx), "knowledge.learn", tenant, write=False
            ) as (unit, _):
                due = await (await knowledge_data(unit)).due(self.page)
            for batch in due:
                try:
                    if await self.learn(ctx, batch):
                        learned[ctx.tenant] += 1
                except EAIEFError as exc:
                    failed.setdefault(ctx.tenant, []).append(exc.code)
                    await self._failed(ctx, batch, exc)
        return LearnPass(learned, failed)

    async def learn(self, ctx: RequestContext, batch: LearningBatch) -> bool:
        target = delivery_ref(batch, ctx.tenant)
        async with Writes(self.policy).authorised(
            self._request(ctx), "knowledge.learn", target, write=False
        ) as (unit, decision):
            row = await (await delivery_data(unit)).get(target)
            feedback = await self._feedback(unit, batch, row.task.id, ctx.tenant)
            matches = (
                await self._matches(unit, ctx, decision.policy_epoch, target, feedback)
                if self.rules.categories and self.rules.predicates
                else ()
            )
        proposals = []
        for match in matches:
            key = digest([batch.run, batch.delivery, match.feedback.id, match.claim.id])
            command = ProposeKnowledge(
                id=self.policy.ids.new("cmd"),
                tenant=ctx.tenant,
                revision=1,
                created_at=self.policy.clock.now(),
                created_by=ctx.principal,
                idempotency_key=f"learn:{self.rules.version}:{key}",
                claim=match.claim,
                evidence=match.witnesses,
                knowledge_class=self.rules.knowledge_class,
            )
            proposals.append(await self.knowledge.execute(self._request(ctx), command))
        status = "completed" if self.rules.categories and self.rules.predicates else "skipped"
        return await self._record(ctx, batch, row.task, feedback, tuple(proposals), status)

    async def _feedback(
        self, unit: SecurityUnit, batch: LearningBatch, task: str, tenant: str
    ) -> tuple[Ref, ...]:
        if batch.batch != batch.delivery:
            return (Ref("feedback", batch.batch, 1, tenant),)
        data = await knowledge_data(unit)
        found = {
            *await data.addressed("other_registered", batch.delivery),
            *await data.addressed("task", task),
        }
        return tuple(sorted(found, key=lambda r: r.id))

    async def _matches(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        epoch: str,
        target: Ref,
        feedback: tuple[Ref, ...],
    ) -> tuple[Match, ...]:
        """Pair allowlisted feedback with a verified claim whose cited evidence it names exactly."""
        data = await delivery_data(unit)
        row = await data.get(target)
        if (
            not isinstance(row, Delivery)
            or row.disposition not in RELEASED
            or row.validation is None
        ):
            return ()
        validation = await (await unit.repository(Validation)).get(row.validation)
        if validation.outcome != "passed":
            return ()
        offered = []
        repo = await unit.repository(Feedback)
        for key in feedback:
            item = await repo.get(key)
            if item.category in self.rules.categories and item.evidence:
                offered.append((key, frozenset(item.evidence)))
        if not offered:
            return ()
        view = await audience(unit, ctx, epoch)
        now = self.policy.clock.now()
        matches = []
        for stored in await data.claims(target):
            if not (stored.present and stored.material and stored.outcome == "supported"):
                continue
            claim = await (await unit.repository(Claim)).get(stored.claim)
            check = await (await unit.repository(ClaimAssessment)).get(stored.assessment)
            if (
                claim.predicate not in self.rules.predicates
                or len(claim.subjects) < 2
                or not check.identity_matches
                or not check.authoritative
                or not check.final_in_force
                or not check.conclusion_supported
                or check.competing_evidence
                or not claim.citations
                or not set(claim.citations) <= set(check.witnesses)
            ):
                continue
            # The proposal pins the claim and exactly its cited evidence, all of it witnessed.
            witnesses = frozenset(claim.citations)
            for key, named in offered:
                if named != witnesses:
                    continue
                try:
                    for witness in sorted(witnesses, key=lambda r: r.id):
                        await usable(unit, view, witness, now)
                except EAIEFError:
                    # Evidence knowledge could no longer rest on: the match is rejected, not failed.
                    continue
                ordered = tuple(sorted(witnesses, key=lambda r: r.id))
                matches.append(Match(key, stored.claim, ordered))
        return tuple(matches)

    async def _record(
        self,
        ctx: RequestContext,
        batch: LearningBatch,
        task: Ref,
        feedback: tuple[Ref, ...],
        proposals: tuple[Ref, ...],
        status: str,
    ) -> bool:
        request = self._request(ctx)
        target = delivery_ref(batch, ctx.tenant)
        try:
            async with Writes(self.policy).authorised(
                request, "knowledge.learn", target, write=True
            ) as (unit, decision):
                # Another pass that finished this batch first wins; this one writes nothing.
                await (await knowledge_data(unit)).learned(batch)
                record = await self._append(unit, ctx, target, task, feedback, proposals, status)
                await self.policy.change_record(
                    unit,
                    request,
                    decision,
                    JsonObject({"batch": batch.batch, "record": record.id, "status": status}),
                )
        except StorageConflict:
            return False
        return True

    async def _append(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        target: Ref,
        task: Ref,
        feedback: tuple[Ref, ...],
        proposals: tuple[Ref, ...],
        status: str,
    ) -> LearnRecord:
        record = LearnRecord(
            id=self.policy.ids.new("klr"),
            tenant=ctx.tenant,
            revision=1,
            created_at=self.policy.clock.now(),
            created_by=ctx.principal,
            task=task,
            delivery=target,
            feedback=feedback,
            proposals=proposals,
            status=status,
            evaluation=DEFERRED,
        )
        await (await unit.repository(LearnRecord)).append(record, 0)
        return record

    async def _failed(self, ctx: RequestContext, batch: LearningBatch, error: EAIEFError) -> None:
        """The batch stays due for the next pass. The failure is recorded under its identity."""
        request = self._request(ctx)
        target = delivery_ref(batch, ctx.tenant)
        try:
            async with Writes(self.policy).authorised(
                request, "knowledge.learn", target, write=True
            ) as (unit, decision):
                row = await (await delivery_data(unit)).get(target)
                record = await self._append(unit, ctx, target, row.task, (), (), "failed")
                await self.policy.change_record(
                    unit,
                    request,
                    decision,
                    JsonObject(
                        {
                            "batch": batch.batch,
                            "record": record.id,
                            "status": "failed",
                            "error": error.code,
                        }
                    ),
                )
        except EAIEFError:
            return
