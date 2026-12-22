"""The sole knowledge lifecycle writer."""

from dataclasses import asdict

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    AcceptKnowledge,
    DeleteKnowledge,
    Event,
    JsonObject,
    KnowledgeItem,
    KnowledgeTransition,
    ProposeKnowledge,
    PublishKnowledge,
    QuarantineKnowledge,
    RecordKnowledgeReview,
    RejectKnowledge,
    RevokeKnowledge,
    StateChange,
    VerificationProcedure,
    VerifyKnowledge,
    transition,
)
from eaief.model import KnowledgeState as State
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes

from .notices import issue
from .records import Writer, execute, ref
from .reviews import KnowledgeRules, ReviewResult, commitment, record, reviews

Promotion = VerifyKnowledge | AcceptKnowledge | PublishKnowledge
Withdrawal = QuarantineKnowledge | RejectKnowledge | RevokeKnowledge
Request = ProposeKnowledge | RecordKnowledgeReview | Promotion | Withdrawal | DeleteKnowledge
ACTIONS = {
    ProposeKnowledge: "propose",
    RecordKnowledgeReview: "review",
    VerifyKnowledge: "verify",
    AcceptKnowledge: "accept",
    PublishKnowledge: "publish",
    RejectKnowledge: "reject",
    QuarantineKnowledge: "quarantine",
    RevokeKnowledge: "revoke",
    DeleteKnowledge: "delete",
}


async def history(w: Writer, key: Ref) -> tuple[KnowledgeItem, ...]:
    repo = await w.unit.repository(KnowledgeItem)
    exact = await repo.get(key)
    rows = await repo.history(key.id)
    if rows[-1] != exact:
        raise StorageConflict("Knowledge revision changed.")
    return rows


async def affected(w: Writer, item: KnowledgeItem) -> tuple[Ref, ...]:
    """Every dependant recorded against any revision of the item, each once, in edge order.

    A use or a derived item records the exact revision it relied on. A later stop of the item
    starts from a later revision, so it resolves the item back to all its revisions.
    """
    data = await knowledge_data(w.unit)
    found: dict[Ref, None] = {}
    for revision in await (await w.unit.repository(KnowledgeItem)).history(item.id):
        for dependant in await data.dependants(ref(revision)):
            found.setdefault(dependant, None)
    return tuple(found)


async def move(
    w: Writer,
    item: KnowledgeItem,
    destination: State,
    reason: str,
    votes: ReviewResult | None = None,
) -> Ref:
    transition("knowledge", item.state.value, destination.value)
    next_item = KnowledgeItem(
        **w.envelope("knw", item),
        claim=item.claim,
        evidence=item.evidence,
        dependencies=item.dependencies,
        series=item.series,
        scope=item.scope,
        knowledge_class=item.knowledge_class,
        valid_from=item.valid_from,
        valid_until=item.valid_until,
        content_digest=item.content_digest,
        state=destination,
    )
    key = await w.append(next_item)
    change = KnowledgeTransition(
        **w.envelope("knt"),
        item=key,
        previous=item.state,
        current=destination,
        reviews=votes.approvals if votes else (),
        reason=reason,
    )
    change_ref = await w.append(change)
    await (await w.unit.outbox()).append(
        Event(
            id=w.policy.ids.new("evt"),
            tenant=w.ctx.tenant,
            revision=1,
            createdat=w.now,
            createdby=w.ctx.principal,
            source="urn:eaief:knowledge",
            subject=item.id,
            time=w.now,
            type=f"eaief.knowledge.{item.state.value}_to_{destination.value}.v1",
            data=StateChange(
                kind="transition",
                previous=item.state.value,
                current=destination.value,
                reason=reason,
            ),
        )
    )
    await w.audit(
        JsonObject(
            {
                "transition": asdict(change_ref),
                "item": asdict(key),
                "reason": reason,
                **({"disregarded": votes.disregarded} if votes else {}),
            }
        )
    )
    data = await knowledge_data(w.unit)
    if destination in (State.REVOKED, State.SUPERSEDED, State.QUARANTINED):
        await issue(
            w.unit,
            w.ctx,
            w.policy.ids,
            w.now,
            ref(w.decision),
            ref(item),
            reason,
            await affected(w, item),
        )
    if item.state == State.ACTIVE and destination != State.SUPERSEDED:
        if item.scope and item.series:
            await data.swap(item.scope, item.series, ref(item), None)
    return key


class Knowledge:
    """Admit authenticated commands. Return immutable receipts, never raw evidence."""

    def __init__(self, policy: Enforcement, rules: KnowledgeRules) -> None:
        self.policy = policy
        self.rules = rules

    async def execute(self, ctx: RequestContext, command: Request) -> Ref:
        target = command.claim if isinstance(command, ProposeKnowledge) else command.item

        async def apply(w: Writer) -> Ref | None:
            if isinstance(command, ProposeKnowledge):
                return await self._propose(w, command)
            rows = await history(w, command.item)
            item = rows[-1]
            if isinstance(command, DeleteKnowledge):
                if await (await knowledge_data(w.unit)).holds(command.item, w.now):
                    return None
                raise InvalidValue("Removal is unavailable.")
            if isinstance(command, RevokeKnowledge):
                return await move(w, item, State.REVOKED, command.reason)
            if isinstance(command, QuarantineKnowledge):
                return await move(w, item, State.QUARANTINED, command.reason)
            if isinstance(command, RejectKnowledge):
                return await move(w, item, State.REJECTED, command.reason)
            if isinstance(command, RecordKnowledgeReview):
                return await record(w, rows, command, self.rules.rule(item.knowledge_class))
            return await self._promote(w, rows, command)

        return await execute(
            self.policy, ctx, "knowledge." + ACTIONS[type(command)], target, command, apply
        )

    async def read(self, ctx: RequestContext, item: Ref) -> KnowledgeItem:
        """A reviewer's read of any revision, candidates included. Tasks use KnowledgeUse."""
        async with Writes(self.policy).authorised(ctx, "knowledge.read", item, write=False) as (
            unit,
            _,
        ):
            return await (await unit.repository(KnowledgeItem)).get(item)

    async def _propose(self, w: Writer, command: ProposeKnowledge) -> Ref:
        fields = w.envelope("knw")
        rule = self.rules.rule(command.knowledge_class or self.rules.default_class)
        raw = KnowledgeItem(
            **fields,
            state=State.RAW,
            series=command.series or fields["id"],
            scope=command.scope or self.rules.default_scope,
            knowledge_class=rule.knowledge_class,
            valid_from=command.valid_from or w.now,
            valid_until=command.valid_until,
            claim=command.claim,
            evidence=command.evidence,
            dependencies=command.dependencies or (),
        )
        address, parents = await commitment(w, raw, w.ctx)
        item = KnowledgeItem.model_validate_json(
            canonical_json(
                raw.model_dump(mode="json", exclude={"digest"}) | {"content_digest": address}
            )
        )
        await w.append(item)
        result = await move(w, item, State.CANDIDATE, "Proposed for review.")
        await (await knowledge_data(w.unit)).link(parents, result)
        return result

    async def _promote(self, w: Writer, rows: tuple[KnowledgeItem, ...], command: Promotion) -> Ref:
        item = rows[-1]
        rule = self.rules.rule(item.knowledge_class)
        if isinstance(command, VerifyKnowledge):
            profile = await (await w.unit.repository(VerificationProcedure)).get(command.profile)
            if profile.method != rule.profile:
                raise InvalidValue("The verification profile does not match the class.")
            destination, reason = State.VERIFIED, "Verification completed."
        else:
            if command.content_digest != item.content_digest:
                raise StorageConflict("Knowledge content digest changed.")
            destination = State.ACCEPTED if isinstance(command, AcceptKnowledge) else State.ACTIVE
            reason = command.reason
        transition("knowledge", item.state.value, destination.value)
        votes = await reviews(w, rows, destination, rule)
        data = await knowledge_data(w.unit)
        if isinstance(command, PublishKnowledge):
            if not item.scope or not item.series:
                raise InvalidValue("Missing publication slot.")
            prior = await data.active(item.scope, item.series)
            if prior != command.replaces:
                raise StorageConflict("Publication slot changed.")
            if prior:
                previous = (await history(w, prior))[-1]
                await move(w, previous, State.SUPERSEDED, reason)
        result = await move(w, item, destination, reason, votes)
        _, parents = await commitment(w, item, w.ctx)
        await data.link(parents, result)
        if isinstance(command, PublishKnowledge) and item.scope and item.series:
            await data.swap(item.scope, item.series, command.replaces, result)
        return result
