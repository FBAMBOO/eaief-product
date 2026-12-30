"""The sole knowledge lifecycle writer."""

from dataclasses import asdict

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    AcceptKnowledge,
    DeleteKnowledge,
    Event,
    JsonObject,
    KnowledgeDeletion,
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
from eaief.ports.context_storage import context_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.context.invalidation import Reason, invalidate
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes

from .flags import delivered
from .footing import affected, flag_deliveries, is_delivery
from .notices import issue
from .records import Writer, execute, ref
from .reviews import KnowledgeRules, ReviewResult, commitment, record, reviews

Promotion = VerifyKnowledge | AcceptKnowledge | PublishKnowledge
Withdrawal = QuarantineKnowledge | RejectKnowledge | RevokeKnowledge
Request = ProposeKnowledge | RecordKnowledgeReview | Promotion | Withdrawal | DeleteKnowledge
# A stop of the item invalidates the packages built on it, with the existing reasons (229.29).
CONTEXT_REASONS: dict[State, Reason] = {
    State.REVOKED: "revoked",
    State.SUPERSEDED: "superseded",
    State.QUARANTINED: "withdrawn",
}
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


async def derivation(w: Writer, dependencies: tuple[Ref, ...], bound: int) -> int:
    """The depth a new item would have, refusing a cycle or a depth over the configured bound.

    An item with no dependencies has depth 0. The walk follows the recorded dependencies of each
    exact revision with an on-path set, so a corrupted cycle is refused rather than followed.
    """
    repo = await w.unit.repository(KnowledgeItem)
    known: dict[Ref, int] = {}

    async def walk(key: Ref, path: frozenset[str]) -> int:
        if key.id in path:
            raise InvalidValue("Knowledge dependencies form a cycle.")
        if key not in known:
            parent = await repo.get(key)
            inner = path | {key.id}
            known[key] = max([await walk(d, inner) for d in parent.dependencies], default=-1) + 1
        return known[key]

    depth = max([await walk(d, frozenset()) for d in dependencies], default=-1) + 1
    if depth > bound:
        raise InvalidValue("Knowledge derivation is deeper than the configured bound.")
    return depth


async def footed(w: Writer, item: Ref) -> None:
    """Refuse, before commit, a revision citing support recorded as lost (unreadable included)."""
    if await (await knowledge_data(w.unit)).stranded(item):
        raise MissingRecord("Support this knowledge rests on is no longer available.")


async def operations(
    w: Writer, dependants: tuple[Ref, ...], rules: KnowledgeRules | None
) -> dict[Ref, str]:
    """On supersession, a derived item of a `flag` class is flagged; everything else is stopped.

    The class setting is read from the derived item's own class. A class the rules do not name,
    or no rules at all, reads as `quarantine` (231.4).
    """
    repo = await w.unit.repository(KnowledgeItem)
    chosen: dict[Ref, str] = {}
    for dependant in dependants:
        if dependant.kind != "knowledge" or rules is None:
            continue
        child = await repo.get(dependant)
        try:
            setting = rules.rule(child.knowledge_class).on_supersession
        except PolicyDenied:
            setting = "quarantine"
        chosen[dependant] = "flag" if setting == "flag" else "invalidate"
    return chosen


async def move(
    w: Writer,
    item: KnowledgeItem,
    destination: State,
    reason: str,
    votes: ReviewResult | None = None,
    rules: KnowledgeRules | None = None,
    told: frozenset[Ref] = frozenset(),
) -> Ref:
    """Append the next state with its transition, event, audit entry and, on a stop, its notice.

    `told` are the tasks and deliveries a loss of support already told in its own commit; the
    notice names them as done and does not tell them again.
    """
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
    if destination in CONTEXT_REASONS:
        dependants = await affected(w.unit, item)
        # Packages built on any revision of the item are invalid from this commit (229.29).
        await invalidate(
            w.unit, w.ctx, ref(item), CONTEXT_REASONS[destination], w.policy.ids, w.now
        )
        packages = tuple(
            sorted(
                await (await context_data(w.unit)).dependents(ref(item)),
                key=lambda r: (r.id, r.revision),
            )
        )
        # A delivery records the exact revisions its task used (229.32). Each delivered one is
        # flagged in this transaction; a withheld one keeps its lineage only.
        deliveries = [d for d in dependants if is_delivery(d)]
        flagged = [d for d in deliveries if await delivered(w.unit, d)]
        chosen = await operations(w, dependants, rules) if destination == State.SUPERSEDED else {}
        chosen |= {d: "flag" if d in flagged else "lineage" for d in deliveries}
        notice = await issue(
            w.unit,
            w.ctx,
            w.policy.ids,
            w.now,
            ref(w.decision),
            ref(item),
            reason,
            (*dependants, *packages),
            operations=chosen,
            done=frozenset((*packages, *deliveries)) | (told & frozenset(dependants)),
        )
        await flag_deliveries(w, tuple(d for d in flagged if d not in told), notice)
    if item.state == State.ACTIVE and destination != State.SUPERSEDED:
        # A stop never depends on the slot (229.18). It clears a slot that names the item and
        # leaves any other, which only a slot put back from an older state can hold (314.5).
        if item.scope and item.series:
            if await data.active(item.scope, item.series) == ref(item):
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
                return await self._delete(w, item, command.reason)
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
        await derivation(w, command.dependencies or (), self.rules.derivation_depth)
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
        await footed(w, result)
        return result

    @staticmethod
    async def _delete(w: Writer, item: KnowledgeItem, reason: str) -> Ref:
        """Take the item out of use as a revocation does, and record that it was a deletion.

        A quarantine or an earlier revocation told every dependant and lets nothing rest on the
        item again, so the record alone is added. A replaced item is still revoked: an item marked
        for review can go on resting on it. No byte is removed (231.5).
        """
        if item.state == State.REJECTED:
            raise InvalidValue("A rejected item was never in use.")
        target = ref(item)
        if item.state not in (State.REVOKED, State.QUARANTINED):
            target = await move(w, item, State.REVOKED, reason)
        return await w.append(KnowledgeDeletion(**w.envelope("kdl"), item=target, reason=reason))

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
                await move(w, previous, State.SUPERSEDED, reason, rules=self.rules)
        result = await move(w, item, destination, reason, votes)
        _, parents = await commitment(w, item, w.ctx)
        await data.link(parents, result)
        await footed(w, result)
        if isinstance(command, PublishKnowledge) and item.scope and item.series:
            await data.swap(item.scope, item.series, command.replaces, result)
        return result
