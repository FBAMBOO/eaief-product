"""Return only answer fields authorised against the delivery's present dependencies."""

from dataclasses import dataclass

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import BlankOutputDelivery, JsonObject
from eaief.model.verification import Disposition
from eaief.ports import transaction
from eaief.ports.delivery_storage import Decision, delivery_data
from eaief.services.catalog.witnesses import audience
from eaief.services.context import ContextService
from eaief.services.context.inspection import VisibleItem
from eaief.services.policy.enforcement import authority


@dataclass(frozen=True)
class DeliveryView:
    reference: Ref
    disposition: Disposition
    reasons: tuple[str, ...]
    delivered_answer: str | None


@dataclass(frozen=True)
class RawDeliveryView(DeliveryView):
    raw_answer: str | None


def address(row: Decision) -> Ref:
    return Ref("other_registered", row.id, row.revision, row.tenant)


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
            if raw and raw_allowed:
                return RawDeliveryView(target, row.disposition, reasons, delivered, raw_text)
            return DeliveryView(target, row.disposition, reasons, delivered)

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
