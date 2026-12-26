"""Maintain tenant-local dependencies and invalidate packages in the producer's transaction."""

from dataclasses import asdict
from typing import Literal

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import (
    ContextPackage,
    Event,
    Evidence,
    InformationObject,
    JsonObject,
    RevisionNotice,
)
from eaief.model.base import Instant
from eaief.model.context_address import context_ref
from eaief.ports import SecurityUnit
from eaief.ports.context_storage import context_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.source_storage import source_data

Reason = Literal["erased", "revoked", "withdrawn", "superseded", "unreadable"]
# Kinds whose loss strands the knowledge resting on them. A stopped knowledge item reaches the
# items derived from it through its own notice instead (229.33).
FOOTING = ("evidence", "information", "source")


async def index_dependencies(unit: SecurityUnit, package: ContextPackage) -> None:
    reference = context_ref(package)
    causes = {item.evidence for item in package.items}
    causes.update(omission.evidence for omission in package.omissions if omission.evidence)
    causes.update(ref for conflict in package.conflicts for ref in conflict.sides)
    objects = {item.object_ref for item in package.items if item.object_ref is not None}
    evidence = await unit.repository(Evidence)
    for cause in causes:
        objects.add((await evidence.get(cause)).object_ref)
    sources = await unit.repository(InformationObject)
    dependencies = (
        causes | objects | {(await sources.get(ref)).provenance.source for ref in objects}
    )
    # A knowledge item reached the package through its evidence-backed item (229.25). Any stop of
    # the item, on any later revision, reaches the package through this key (229.29).
    dependencies.update(item.knowledge for item in package.items if item.knowledge is not None)
    state = await unit.security()
    for target in dependencies:
        await state.put(
            f"context-dependency/{target.kind}/{target.id}",
            digest(asdict(reference)),
            JsonObject(asdict(reference)),
        )


async def check_holds(unit: SecurityUnit, obj: Ref, source: Ref, now: Instant) -> bool:
    data = await knowledge_data(unit)
    return bool(await data.holds(obj, now) or await data.holds(source, now))


async def strand(unit: SecurityUnit, cause: Ref, reason: Reason) -> None:
    """Record lost footing for the knowledge that rests on the cause, in this transaction.

    Knowledge records its evidence, source object and source as parents. From this commit a use
    of any item resting on the cause is refused; the governed notice pass then quarantines each
    one with its own transition and notice (229.34).

    An unreadable report is recorded even when nothing rests on the cause yet: the evidence's own
    checks still pass, so the record is the only thing that refuses a later proposal, promotion or
    use citing it (245.4.5). Other losses are visible to those checks themselves.
    """
    if cause.kind not in FOOTING:
        return
    data = await knowledge_data(unit)
    if reason != "unreadable" and not await data.resting(cause.kind, cause.id):
        return
    if await data.stop(cause) is not None:
        await (await unit.security()).put(
            "knowledge-footing",
            digest(asdict(cause)),
            JsonObject({"reason": reason}),
        )


async def invalidate(
    unit: SecurityUnit,
    ctx: RequestContext,
    cause: Ref,
    reason: Reason,
    ids: IdGenerator,
    now: Instant,
) -> tuple[Ref, ...]:
    """Run in the authorised source, catalogue or revocation writer; repeat calls are inert."""
    if cause.tenant != ctx.tenant:
        raise MissingRecord("Context dependency unavailable.")
    if cause.kind not in (*FOOTING, "knowledge") or reason not in (
        "erased",
        "revoked",
        "withdrawn",
        "superseded",
        "unreadable",
    ):
        raise InvalidValue(
            "Supply a source, object, evidence or knowledge dependency and its invalidation reason."
        )
    data = await context_data(unit)
    refs = set(await data.dependents(cause))
    if cause.kind == "source":
        # Older packages have object and evidence indexes only. Seek this source's heads.
        from eaief.kernel.canonical import canonical_json
        from eaief.services.sources.objects import Head

        objects = await source_data(unit)
        after = ""
        while page := await objects.page("object_heads", cause.id, after, 128):
            for raw in page.values():
                head = Head.model_validate_json(canonical_json(raw.unpack()))
                refs.update(await data.dependents(head.object_ref))
            after = max(page)
    state = await unit.security()
    if reason == "erased":
        from eaief.services.sources.objects import object_head

        if cause.kind != "information":
            raise InvalidValue("Erasure requires a source object.")
        obj = await (await unit.repository(InformationObject)).get(cause)
        deleted_head = await object_head(
            await source_data(unit), obj.provenance.source, obj.provenance.locator
        )
        if (
            deleted_head is None
            or not deleted_head.deleted
            or deleted_head.object_ref.id != cause.id
        ):
            raise StorageConflict("Erasure requires a committed or staged source tombstone.")
        if await check_holds(unit, cause, obj.provenance.source, now):
            await (await knowledge_data(unit)).preserve(cause, obj.provenance.source)
        await data.erase(cause)
    await strand(unit, cause, reason)
    changed = []
    for ref in sorted(refs, key=lambda item: (item.id, item.revision)):
        key = digest(asdict(ref))
        cause_key = digest([asdict(ref), cause.kind, cause.id])
        if await state.get("context-invalid-cause", cause_key) is None:
            await state.put("context-invalid-cause", cause_key, JsonObject({"reason": reason}))
        if await state.get("context-invalidated", key) is not None:
            continue
        await state.put(
            "context-invalidated", key, JsonObject({"reason": reason, "cause": asdict(cause)})
        )
        await (await unit.outbox()).append(
            Event(
                id=ids.new("evt"),
                revision=1,
                tenant=ctx.tenant,
                createdat=now,
                createdby=ctx.principal,
                source="urn:eaief:context",
                subject=ref.id,
                time=now,
                type="eaief.context.invalidated.v1",
                data=RevisionNotice(kind="revision", record=ref, evidence=(cause,), reason=reason),
            )
        )
        changed.append(ref)
    return tuple(changed)
