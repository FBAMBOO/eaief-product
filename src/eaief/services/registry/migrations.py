"""Immutable declarative migrations, read-only simulation and fenced, resumable application."""

from dataclasses import asdict, dataclass

import anyio
from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.ids import parse_id
from eaief.kernel.refs import Ref
from eaief.model import (
    InformationObject,
    JsonObject,
    Lease,
    PolicyDecision,
    TypeDefinition,
    TypedPayload,
)
from eaief.model.base import Value
from eaief.model.information import LifecycleStatus
from eaief.model.policy import reference
from eaief.ports import SecurityUnit, transaction
from eaief.ports.source_storage import payload_registry, source_data
from eaief.services.policy.enforcement import authority
from eaief.services.sources.archive import require_lease
from eaief.services.sources.objects import Head, object_head, save_head

from .catalog import Catalog, notice, record_validation, resolve, tenant_ref
from .definitions import RegisteredType, TypeKey
from .mappings import MappingPlan


class Migration(Value):
    source: TypeKey
    target: TypeKey
    plan: MappingPlan


@dataclass(frozen=True)
class ResolvedMigration:
    source: RegisteredType
    target: RegisteredType
    plan: MappingPlan

    def preview(self, obj: InformationObject) -> TypedPayload:
        payload = obj.payload
        if (payload.type_id, payload.type_revision) != (self.source.key.name, self.source.revision):
            raise InvalidValue("The object does not carry the migration's source type revision.")
        if obj.lifecycle_status == LifecycleStatus.REVOKED:
            raise StorageConflict("A withdrawn object cannot be migrated.")
        return TypedPayload(
            type_id=self.target.key.name,
            type_revision=self.target.revision,
            content=self.plan.transform(
                self.source.definition, self.target.definition, payload.content
            ),
        )


async def load_migration(
    unit: SecurityUnit, ctx: RequestContext, migration: Ref
) -> ResolvedMigration:
    if (
        migration.kind != "other_registered"
        or migration.tenant != ctx.tenant
        or migration.revision != 1
    ):
        raise MissingRecord("Migration unavailable.")
    parse_id(migration.id, expected_prefix="mig")
    row = await (await source_data(unit)).get("type_migrations", "registered", migration.id)
    if row is None:
        raise MissingRecord("Migration unavailable.")
    spec = Migration.model_validate_json(canonical_json(row.unpack()))
    if spec.source.tenant != ctx.tenant or spec.target.tenant != ctx.tenant:
        raise MissingRecord("Migration unavailable.")
    source, target = await resolve(unit, spec.source), await resolve(unit, spec.target)
    spec.plan.check(source.definition, target.definition)
    return ResolvedMigration(source, target, spec.plan)


def selection(objects: tuple[Ref, ...]) -> JsonObject:
    if len(objects) > 256:
        return JsonObject({"count": len(objects)})
    return JsonObject({"objects": [asdict(ref) for ref in objects]})


def check_selection(ctx: RequestContext, objects: tuple[Ref, ...]) -> None:
    if not 1 <= len(objects) <= 256 or len(set(objects)) != len(objects):
        raise InvalidValue("Select between 1 and 256 distinct pinned object revisions.")
    if any(ref.tenant != ctx.tenant or ref.kind != "information" for ref in objects):
        raise MissingRecord("Object revision unavailable.")


async def current_object(unit: SecurityUnit, ref: Ref) -> tuple[InformationObject, Head | None]:
    """Check availability at the selected revision before exposing or changing its payload."""
    repo = await unit.repository(InformationObject)
    obj = await repo.get(ref)
    head = await object_head(await source_data(unit), obj.provenance.source, obj.provenance.locator)
    if head is not None:
        if head.object_ref != ref or head.withheld or head.deleted:
            raise StorageConflict("The locator no longer serves the selected object revision.")
    else:
        try:
            await repo.get(Ref("information", ref.id, ref.revision + 1, ref.tenant))
        except MissingRecord:
            pass
        else:
            raise StorageConflict("The selected revision was superseded.")
    return obj, head


class TypeRegistry(Catalog):
    """Register immutable plans, preview pinned inputs and migrate their live revisions."""

    async def register_migration(
        self, ctx: RequestContext, source: TypeKey, target: TypeKey, plan: MappingPlan
    ) -> Ref:
        """Check and register one immutable plan between two distinct tenant-local versions."""
        migration = Migration(source=source, target=target, plan=plan)
        pair: dict[str, JsonValue] = {"source": source.model_dump(), "target": target.model_dump()}

        async def register(unit: SecurityUnit) -> JsonObject:
            if source == target:
                raise InvalidValue("Choose distinct source and destination versions.")
            first, last = await resolve(unit, source), await resolve(unit, target)
            plan.check(first.definition, last.definition)
            data = await source_data(unit)
            key = digest(pair)
            prior = await data.get("type_migrations", "pairs", key)
            document = JsonObject(migration.model_dump(mode="json"))
            if prior:
                saved = await data.get("type_migrations", "registered", str(prior.unpack()["id"]))
                if saved != document:
                    raise StorageConflict("A different mapping already owns this version pair.")
                return prior
            ref = Ref("other_registered", self.policy.ids.new("mig"), 1, ctx.tenant)
            result = JsonObject(asdict(ref))
            await data.put("type_migrations", "registered", ref.id, document)
            await data.put("type_migrations", "pairs", key, result)
            await record_validation(
                unit,
                self.policy,
                ctx,
                ref,
                "Registered migration mapping checked against both type versions.",
            )
            return result

        owner = target.tenant if target.tenant != ctx.tenant else source.tenant
        result = await self.policy.change(
            ctx,
            "admin.type.migration.register",
            tenant_ref(owner),
            JsonObject(pair | {"mapping_digest": digest(plan.model_dump(mode="json"))}),
            register,
        )
        return Ref("other_registered", str(result.unpack()["id"]), 1, ctx.tenant)

    async def dry_run(
        self, ctx: RequestContext, migration: Ref, objects: tuple[Ref, ...]
    ) -> tuple[TypedPayload, ...]:
        """Simulate all pinned inputs under one preview decision, preserving domain state."""
        await self.policy.enforce(
            ctx, "type.migration.preview", migration, attributes=selection(objects)
        )
        check_selection(ctx, objects)
        async with transaction(self.policy.store, ctx, False) as unit:
            prepared = await load_migration(unit, ctx, migration)
            previews = []
            for ref in objects:
                obj, _ = await current_object(unit, ref)
                previews.append(prepared.preview(obj))
            return tuple(previews)

    async def preview(self, ctx: RequestContext, migration: Ref, obj: Ref) -> TypedPayload:
        """Return the exact target payload for the pinned object under the preview permission."""
        return (await self.dry_run(ctx, migration, (obj,)))[0]

    async def _apply_one(
        self,
        ctx: RequestContext,
        decision: PolicyDecision,
        lease: Lease,
        ref: Ref,
        prepared: ResolvedMigration,
    ) -> Ref:
        async with transaction(self.policy.store, ctx) as unit:
            await require_lease(unit, lease)
            await self._authorized(unit, ctx, decision)
            data = await source_data(unit)
            key = f"{ref.id}/{ref.revision}"
            receipt = await data.get("type_migrations", lease.resource.id, key)
            if receipt is not None:
                if receipt.unpack() != {"revision": ref.revision + 1}:
                    raise StorageIntegrity(
                        "The migration receipt does not identify the next revision."
                    )
                return Ref("information", ref.id, ref.revision + 1, ctx.tenant)
            repo = await unit.repository(InformationObject)
            original, head = await current_object(unit, ref)
            payload = prepared.preview(original)
            fields = original.model_dump(mode="json", exclude={"digest"})
            fields.update(
                payload=payload.model_dump(mode="json"),
                revision=original.revision + 1,
                created_by=ctx.principal,
                created_at=self.policy.clock.now().isoformat(),
            )
            registry = await payload_registry(
                data,
                await unit.repository(TypeDefinition),
                ctx.tenant,
                payload.type_id,
                payload.type_revision,
            )
            migrated = InformationObject.model_validate_json(
                canonical_json(fields), context=registry
            )
            await repo.append(migrated, original.revision)
            result = Ref("information", original.id, migrated.revision, ctx.tenant)
            if head:
                await save_head(
                    data,
                    original.provenance.source,
                    Head(
                        locator=head.locator,
                        address=head.address,
                        object_ref=result,
                        erased=head.erased,
                    ),
                )
            await notice(
                unit,
                self.policy,
                ctx,
                result,
                "eaief.information.validated.v1",
                "Payload migrated.",
                (lease.resource, reference(decision)),
            )
            await data.put(
                "type_migrations",
                lease.resource.id,
                key,
                JsonObject({"revision": migrated.revision}),
            )
            await self.policy.change_record(
                unit, ctx, decision, JsonObject({"object": asdict(result)})
            )
            return result

    @staticmethod
    async def _authorized(
        unit: SecurityUnit, ctx: RequestContext, decision: PolicyDecision
    ) -> None:
        current = await authority(unit, ctx)
        binding = await (await unit.security()).get("identity-decision", decision.id)
        if (
            current.caller is None
            or current.address != decision.policy_epoch
            or binding is None
            or current.binding != binding.unpack().get("binding")
        ):
            raise StorageConflict("The migration's administrative authorization changed.")

    async def apply(
        self, ctx: RequestContext, migration: Ref, objects: tuple[Ref, ...]
    ) -> tuple[Ref, ...]:
        """Apply each pinned input once. Retry the selection after an interruption or lease expiry."""
        arguments = selection(objects)
        decision = await self.policy.enforce(
            ctx, "admin.type.migration.apply", migration, attributes=arguments
        )
        check_selection(ctx, objects)
        async with transaction(self.policy.store, ctx) as unit:
            await self._authorized(unit, ctx, decision)
            prepared = await load_migration(unit, ctx, migration)
            data = await source_data(unit)
            key = digest({"actor": ctx.principal, "request": ctx.request_id})
            binding = JsonObject(
                {"selection": digest(arguments.unpack()), "migration": migration.id}
            )
            previous = await data.get("type_migrations", "apply_requests", key)
            if previous is not None and previous != binding:
                raise StorageConflict("This request is bound to a different migration selection.")
            await data.put("type_migrations", "apply_requests", key, binding)
            lease = await (await unit.leases()).acquire(migration, self.policy.ids.new("run"), 300)
        try:
            return tuple(
                [await self._apply_one(ctx, decision, lease, ref, prepared) for ref in objects]
            )
        finally:
            with anyio.CancelScope(shield=True):
                async with transaction(self.policy.store, ctx) as unit:
                    leases = await unit.leases()
                    if lease.expires_at > self.policy.clock.now():
                        await leases.release(lease)
