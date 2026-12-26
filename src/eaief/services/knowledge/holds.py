"""Preservation covers exact support, even after withdrawal from ordinary use."""

from dataclasses import asdict, dataclass

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    Claim,
    DeleteSourceObject,
    Evidence,
    Hold,
    InformationObject,
    JsonObject,
    KnowledgeItem,
    PlaceHold,
    ReleaseHold,
    Revision,
    Source,
    Tombstone,
)
from eaief.ports import SecurityUnit
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.source_storage import source_data
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes
from eaief.services.sources.objects import ObjectWriter, object_head

from .records import Writer, execute, ref


async def support(unit: SecurityUnit, target: Ref) -> dict[Ref, Revision]:
    rows: dict[Ref, Revision] = {}
    pending = [target]
    while pending:
        key = pending.pop()
        if key in rows:
            continue
        row: Revision
        if key.kind == "knowledge":
            item = await (await unit.repository(KnowledgeItem)).get(key)
            pending.extend((item.claim, *item.evidence, *item.dependencies))
            row = item
        elif key.kind == "evidence":
            evidence = await (await unit.repository(Evidence)).get(key)
            pending.append(evidence.object_ref)
            row = evidence
        elif key.kind == "information":
            row = await (await unit.repository(InformationObject)).get(key)
        elif key.kind == "source":
            row = await (await unit.repository(Source)).get(key)
        elif key.kind == "other_registered" and key.id.startswith("clm_"):
            claim = await (await unit.repository(Claim)).get(key)
            pending.extend(claim.citations)
            row = claim
        else:
            raise InvalidValue("Unsupported preservation target.")
        rows[key] = row
    return rows


@dataclass(frozen=True)
class Preservation:
    records: tuple[Revision, ...]
    segments: tuple[bytes, ...]


class Holds:
    """Separate local deletion, upstream disappearance and preservation inspection."""

    def __init__(self, policy: Enforcement, *, maintenance: str | None = None) -> None:
        self.policy = policy
        self.maintenance = maintenance

    async def place(self, ctx: RequestContext, command: PlaceHold) -> Ref:
        async def apply(writer: Writer) -> Ref:
            if command.expires_at is not None and command.expires_at <= writer.now:
                raise InvalidValue("A new hold must expire in the future.")
            rows = await support(writer.unit, command.target)
            data = await knowledge_data(writer.unit)
            for r in rows.values():
                if isinstance(r, InformationObject):
                    head = await object_head(
                        await source_data(writer.unit), r.provenance.source, r.provenance.locator
                    )
                    if head is None or head.deleted:
                        raise MissingRecord("Cannot preserve deleted material.")
            record = Hold(
                **writer.envelope("hld"),
                target=command.target,
                reason=command.reason,
                expires_at=command.expires_at,
            )
            result = await writer.append(record)
            await data.hold(record, set(rows))
            return result

        return await execute(self.policy, ctx, "hold.place", command.target, command, apply)

    async def inspect(self, ctx: RequestContext, hold: Ref) -> Preservation:
        async with Writes(self.policy).authorised(ctx, "hold.inspect", hold, write=True) as (
            unit,
            decision,
        ):
            record = await (await unit.repository(Hold)).get(hold)
            data = await knowledge_data(unit)
            if hold not in await data.holds(record.target, self.policy.clock.now()):
                raise MissingRecord("Preservation has ended.")
            rows = await support(unit, record.target)
            bodies: list[bytes] = []
            for key in rows:
                if key.kind == "information":
                    bodies.extend(await data.preserved(key))
            await self.policy.change_record(
                unit, ctx, decision, JsonObject({"inspected": asdict(hold)})
            )
            return Preservation(tuple(rows.values()), tuple(bodies))

    async def release(self, ctx: RequestContext, command: ReleaseHold) -> Ref:
        async def apply(writer: Writer) -> Ref:
            return await self._end(writer, command.hold, command.reason, False)

        return await execute(self.policy, ctx, "hold.release", command.hold, command, apply)

    async def _end(self, writer: Writer, hold: Ref, reason: str, expiry: bool) -> Ref:
        prior = await (await writer.unit.repository(Hold)).get(hold)
        if prior.released_at or expiry != (
            prior.expires_at is not None and prior.expires_at <= writer.now
        ):
            raise StorageConflict("The hold is not eligible for this operation.")
        result = await writer.append(
            Hold(
                **writer.envelope("hld", prior),
                target=prior.target,
                reason=prior.reason,
                expires_at=prior.expires_at,
                released_at=writer.now,
                released_by=writer.ctx.principal,
                release_reason=reason,
            )
        )
        removed = await (await knowledge_data(writer.unit)).end_hold(hold, writer.now)
        await writer.audit(
            JsonObject({"ended": asdict(hold), "reason": reason, "segments_removed": removed})
        )
        return result

    async def expire(self, ctx: RequestContext, tenant: Ref, limit: int) -> int:
        if ctx.principal != self.maintenance or tenant.id != ctx.tenant or limit <= 0:
            raise PolicyDenied("Hold expiry requires the configured maintenance principal.")
        async with Writes(self.policy).authorised(ctx, "hold.expire", tenant, write=True) as (
            unit,
            decision,
        ):
            state = await unit.security()
            key = ctx.principal + "/" + ctx.request_id
            prior = await state.get("hold-expiry", key)
            if prior:
                if prior.unpack()["limit"] != limit:
                    raise StorageConflict("Expiry page size changed.")
                return int(str(prior.unpack()["count"]))
            writer = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
            batch = await (await knowledge_data(unit)).expiring(writer.now, limit)
            for hold in batch:
                await self._end(writer, hold, "Preservation expired.", True)
            await state.put("hold-expiry", key, JsonObject({"limit": limit, "count": len(batch)}))
            return len(batch)

    async def delete_source(self, ctx: RequestContext, command: DeleteSourceObject) -> Ref:
        async def apply(writer: Writer) -> Ref | None:
            obj = await (await writer.unit.repository(InformationObject)).get(command.target)
            source = obj.provenance.source
            head = await object_head(await source_data(writer.unit), source, obj.provenance.locator)
            if head is None or head.deleted or head.object_ref != command.target:
                raise StorageConflict("Source object changed.")
            data = await knowledge_data(writer.unit)
            if await data.holds(command.target, writer.now) or await data.holds(source, writer.now):
                return None
            tombstone = Tombstone(
                **writer.envelope("tmb"),
                source=source,
                locator=obj.provenance.locator,
                deleted_at=writer.now,
            )
            await ObjectWriter(
                ctx, self.policy.ids, source, ref(writer.decision), writer.now
            ).delete(writer.unit, tombstone)
            return ref(tombstone)

        return await execute(self.policy, ctx, "source.delete", command.target, command, apply)
