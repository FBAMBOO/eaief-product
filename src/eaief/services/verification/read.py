"""Return only answer fields authorised against the delivery's present dependencies."""

from dataclasses import dataclass, field

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import BlankOutputDelivery, InvalidationNotice, JsonObject, KnowledgeFlag
from eaief.model.verification import Disposition
from eaief.ports import SecurityUnit, transaction
from eaief.ports.delivery_storage import Decision, delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.catalog.witnesses import audience
from eaief.services.context import ContextService
from eaief.services.context.inspection import VisibleItem
from eaief.services.policy.enforcement import authority


@dataclass(frozen=True)
class FlagView:
    """A review flag on this delivery: its current revision, status and the stop's reason."""

    reference: Ref
    status: str
    reason: str


@dataclass(frozen=True)
class DeliveryView:
    reference: Ref
    disposition: Disposition
    reasons: tuple[str, ...]
    delivered_answer: str | None
    # A read projection (229.32): the stored delivery and its wire are unchanged.
    flags: tuple[FlagView, ...] = field(default=(), kw_only=True)


@dataclass(frozen=True)
class RawDeliveryView(DeliveryView):
    raw_answer: str | None


def address(row: Decision) -> Ref:
    return Ref("other_registered", row.id, row.revision, row.tenant)


async def flags(unit: SecurityUnit, target: Ref, disclosed: bool) -> tuple[FlagView, ...]:
    """Every flag on the exact delivery version, open or closed, in notice order.

    The stop's reason is free text from its reviewer: like the gate's own reasons, it is shown only
    to a reader who may see all of the delivery's dependencies.
    """
    found = []
    for key in await (await knowledge_data(unit)).marks(target):
        flag = (await (await unit.repository(KnowledgeFlag)).history(key.id))[-1]
        notice = await (await unit.repository(InvalidationNotice)).get(flag.notice)
        found.append(
            FlagView(
                Ref("other_registered", flag.id, flag.revision, flag.tenant),
                flag.status,
                notice.reason if disclosed else "knowledge_notice",
            )
        )
    return tuple(found)


class DeliveryReader:
    def __init__(self, context: ContextService):
        self.context = context

    async def read(
        self, ctx: RequestContext, task: Ref, target: Ref, *, raw: bool = False
    ) -> DeliveryView:
        try:
            return await self._read(ctx, task, target, raw)
        except (MissingRecord, PolicyDenied):
            raise MissingRecord("Delivery unavailable.") from None

    async def _read(self, ctx: RequestContext, task: Ref, target: Ref, raw: bool) -> DeliveryView:
        if task.tenant != ctx.tenant or task.kind != "task" or target.tenant != ctx.tenant:
            raise MissingRecord("Delivery unavailable.")
        policy = self.context.policy
        task_read = await policy.enforce(ctx, "delivery.read", task, bind_identity=True)
        async with transaction(policy.store, ctx, write=False) as unit:
            row = await (await delivery_data(unit)).get(target)
            if row.task != task or row.context is None or row.classification is None:
                raise MissingRecord("Delivery unavailable.")
        attributes = JsonObject({"classification": row.classification})
        read = await policy.enforce(
            ctx, "delivery.read", target, attributes=attributes, bind_identity=True
        )
        permits = [task_read, read]
        raw_allowed = raw and row.disposition == "released"
        if raw and not raw_allowed:
            try:
                permits.append(
                    await policy.enforce(
                        ctx, "delivery.raw.read", target, attributes=attributes, bind_identity=True
                    )
                )
                raw_allowed = True
            except PolicyDenied:
                pass
        try:
            resolve = await self.context.inspector.prepare_read(ctx, task, row.context)
        except (PolicyDenied, MissingRecord):
            resolve = None
        async with transaction(policy.store, ctx, write=False) as unit:
            current = await authority(unit, ctx)
            for permit in permits:
                binding = await (await unit.security()).get("identity-decision", permit.id)
                if (
                    permit.policy_epoch != current.address
                    or binding is None
                    or binding.unpack().get("binding") != current.binding
                ):
                    raise MissingRecord("Delivery unavailable.")
            reader = await audience(unit, ctx)
            if not reader.permits(
                lambda t: t == row.tenant,
                lambda levels: row.classification in levels,
                True,
                lambda _: False,
            ):
                raise MissingRecord("Delivery unavailable.")
            delivered = None
            raw_text = None
            complete_access = False
            if resolve is not None:
                view, snap = await resolve(unit)
                data = await delivery_data(unit)
                present = frozenset(i.claim.id for i in await data.claims(target) if i.present)
                needed = await data.witnesses(target, present)
                hidden = {
                    segment.evidence
                    for item, segment in zip(view.items, snap.segments, strict=True)
                    if not isinstance(item, VisibleItem)
                }
                seen = {segment.evidence for segment in snap.segments}
                if needed <= seen and needed.isdisjoint(hidden):
                    delivered = row.delivered_answer
                complete_access = view.verification == "verified" and not hidden
                if raw_allowed and complete_access:
                    raw_text = row.raw_answer
            reasons = (
                (row.check_reason,)
                if isinstance(row, BlankOutputDelivery)
                else tuple(dict.fromkeys(x.code for x in row.check_reasons))
            )
            # Plugin diagnostics may be free text. Disclose only the public decision
            # reason when answer dependencies cannot all be shown to this reader.
            if not complete_access:
                reasons = (row.disposition,)
            marks = await flags(unit, target, complete_access)
            if raw and raw_allowed:
                return RawDeliveryView(
                    target, row.disposition, reasons, delivered, raw_text, flags=marks
                )
            return DeliveryView(target, row.disposition, reasons, delivered, flags=marks)

    async def versions(self, ctx: RequestContext, task: Ref) -> tuple[Ref, ...]:
        if task.tenant != ctx.tenant or task.kind != "task":
            raise MissingRecord("Delivery unavailable.")
        try:
            await self.context.policy.enforce(ctx, "delivery.read", task)
        except PolicyDenied:
            raise MissingRecord("Delivery unavailable.") from None
        async with transaction(self.context.policy.store, ctx, write=False) as unit:
            refs = await (await delivery_data(unit)).versions(task)
        visible = []
        for ref in refs:
            try:
                await self.read(ctx, task, ref)
            except MissingRecord:
                continue
            visible.append(ref)
        return tuple(visible)
