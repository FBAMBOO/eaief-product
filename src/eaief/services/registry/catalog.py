"""Governed registration and exact resolution of tenant-local schema versions."""

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import Event, JsonObject, RevisionNotice, TypeDefinition, Validation
from eaief.model.base import Positive, Text, Value
from eaief.ports import SecurityUnit, transaction
from eaief.ports.registry_storage import RegistryUnit, TypeRegistration
from eaief.ports.source_storage import source_data
from eaief.services.policy import Enforcement

from .definitions import (
    Compatibility,
    Definition,
    RegisteredType,
    TypeKey,
    builtin,
    builtin_definitions,
    classify,
    initial_type,
)


class IndexEntry(Value):
    identifier: Text
    revision: Positive
    version: Text
    compatibility: Compatibility
    reason: Text


def tenant_ref(tenant: str) -> Ref:
    return Ref("other_registered", tenant, 1, tenant)


def _notice(
    policy: Enforcement,
    ctx: RequestContext,
    target: Ref,
    event_type: str,
    reason: str,
    evidence: tuple[Ref, ...],
) -> Event:
    now = policy.clock.now()
    return Event(
        id=policy.ids.new("evt"),
        tenant=ctx.tenant,
        revision=1,
        createdat=now,
        createdby=ctx.principal,
        time=now,
        subject=target.id,
        source="urn:eaief:registry",
        type=event_type,
        data=RevisionNotice(kind="revision", record=target, evidence=evidence, reason=reason),
    )


async def notice(
    unit: SecurityUnit,
    policy: Enforcement,
    ctx: RequestContext,
    target: Ref,
    event_type: str,
    reason: str,
    evidence: tuple[Ref, ...] = (),
) -> None:
    await (await unit.outbox()).append(_notice(policy, ctx, target, event_type, reason, evidence))


def _validation(
    policy: Enforcement,
    ctx: RequestContext,
    target: Ref,
    detail: str,
    evidence: tuple[Ref, ...] = (),
) -> tuple[Validation, Event]:
    result = Validation(
        id=policy.ids.new("val"),
        tenant=ctx.tenant,
        revision=1,
        created_at=policy.clock.now(),
        created_by=ctx.principal,
        target=target,
        outcome="passed",
        evidence=evidence,
        detail=detail,
    )
    event = _notice(
        policy,
        ctx,
        Ref("validation", result.id, 1, ctx.tenant),
        "eaief.validation.completed.v1",
        detail,
        (target, *evidence),
    )
    return result, event


async def record_validation(
    unit: SecurityUnit,
    policy: Enforcement,
    ctx: RequestContext,
    target: Ref,
    detail: str,
    *,
    evidence: tuple[Ref, ...] = (),
) -> None:
    """Publish the catalogued validation result referencing the checked schema or mapping."""
    result, event = _validation(policy, ctx, target, detail, evidence)
    await (await unit.repository(Validation)).append(result, 0)
    await (await unit.outbox()).append(event)


async def stored_type(unit: SecurityUnit, key: TypeKey, entry: IndexEntry) -> RegisteredType:
    ref = Ref("type_registration", entry.identifier, entry.revision, key.tenant)
    record = await (await unit.repository(TypeDefinition)).get(ref)
    if record.type_id != key.name or key.version != entry.version:
        raise StorageIntegrity("The type version disagrees with its index.")
    spec = Definition.model_validate_json(
        canonical_json(record.model_dump(mode="json", include=set(Definition.model_fields)))
    )
    return RegisteredType(
        key=key,
        revision=entry.revision,
        definition=spec,
        compatibility=entry.compatibility,
        reason=entry.reason,
    )


async def resolve(unit: SecurityUnit, key: TypeKey) -> RegisteredType:
    row = await (await source_data(unit)).get("type_versions", key.name, "v/" + key.version)
    if row is not None:
        return await stored_type(
            unit, key, IndexEntry.model_validate_json(canonical_json(row.unpack()))
        )
    portable = builtin(key)
    if portable is None:
        raise MissingRecord("Type version unavailable.")
    return portable


class Catalog:
    """Read portable built-ins immediately and persist immutable versions under administrative policy."""

    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    async def read(self, ctx: RequestContext, key: TypeKey) -> RegisteredType:
        """Read one exact public or tenant-defined version under an ordinary type.read permit."""
        await self.policy.enforce(
            ctx, "type.read", tenant_ref(key.tenant), attributes=JsonObject(key.model_dump())
        )
        async with transaction(self.policy.store, ctx, False) as unit:
            return await resolve(unit, key)

    def _registration(
        self, ctx: RequestContext, version: RegisteredType, identifier: str
    ) -> tuple[IndexEntry, TypeRegistration]:
        key = version.key
        spec = version.definition
        definition = TypeDefinition(
            id=identifier,
            type_id=key.name,
            tenant=ctx.tenant,
            revision=version.revision,
            created_at=self.policy.clock.now(),
            created_by=ctx.principal,
            payload_schema=spec.payload_schema,
            identity_keys=spec.identity_keys,
            temporal_fields=spec.temporal_fields,
            units=spec.units,
            classification=spec.classification,
        )
        entry = IndexEntry(
            identifier=identifier,
            version=key.version,
            revision=version.revision,
            compatibility=version.compatibility,
            reason=version.reason,
        )
        validation, event = _validation(
            self.policy,
            ctx,
            Ref("type_registration", identifier, version.revision, ctx.tenant),
            f"Registered type version {key.version} ({version.compatibility}). {version.reason}",
        )
        return entry, TypeRegistration(
            definition, JsonObject(entry.model_dump(mode="json")), validation, event
        )

    async def _save(
        self, unit: SecurityUnit, ctx: RequestContext, version: RegisteredType, identifier: str
    ) -> IndexEntry:
        entry, rows = self._registration(ctx, version, identifier)
        await (await unit.repository(TypeDefinition)).append(rows.definition, version.revision - 1)
        data = await source_data(unit)
        for index in ("latest", "v/" + version.key.version, f"r/{version.revision}"):
            await data.put("type_versions", version.key.name, index, rows.index)
        await (await unit.repository(Validation)).append(rows.validation, 0)
        await (await unit.outbox()).append(rows.notice)
        return entry

    async def _base(self, unit: SecurityUnit, ctx: RequestContext, name: str) -> IndexEntry | None:
        data = await source_data(unit)
        row = await data.get("type_versions", name, "latest")
        if row is None:
            portable = builtin(TypeKey(tenant=ctx.tenant, name=name, version="1.0"))
            if portable is not None:
                return await self._save(unit, ctx, portable, self.policy.ids.new("typ"))
        return IndexEntry.model_validate_json(canonical_json(row.unpack())) if row else None

    async def install_builtins(self, ctx: RequestContext) -> None:
        """Materialise all packaged first revisions for this tenant, including existing installations."""

        async def install(unit: SecurityUnit) -> JsonObject:
            schemas = builtin_definitions()
            if isinstance(unit, RegistryUnit):
                writer = await unit.initial_types()
                existing = await writer.latest(tuple(schemas))
                for row in existing.values():
                    IndexEntry.model_validate(row.unpack())
                missing = []
                for name, schema in schemas.items():
                    if name not in existing:
                        key = TypeKey(tenant=ctx.tenant, name=name, version="1.0")
                        version = initial_type(key, schema)
                        _, rows = self._registration(ctx, version, self.policy.ids.new("typ"))
                        missing.append(rows)
                if missing:
                    await writer.insert(tuple(missing))
            else:
                for name in schemas:
                    await self._base(unit, ctx, name)
            return JsonObject({"definitions": len(schemas)})

        await self.policy.change(
            ctx,
            "admin.type.register",
            tenant_ref(ctx.tenant),
            JsonObject({"builtin": True}),
            install,
        )

    async def register(
        self, ctx: RequestContext, key: TypeKey, definition: Definition
    ) -> RegisteredType:
        """Register a new major or a backward-readable minor. Refuse rewrites of an immutable version."""

        async def save(unit: SecurityUnit) -> JsonObject:
            definition.check()
            base = await self._base(unit, ctx, key.name)
            previous = None
            if base is not None:
                old_key = TypeKey(tenant=ctx.tenant, name=key.name, version=base.version)
                previous = await stored_type(unit, old_key, base)
                if key == old_key and definition == previous.definition:
                    return JsonObject(previous.model_dump(mode="json"))
                if key.numbers <= old_key.numbers:
                    raise StorageConflict("Type versions must increase.")
            compatibility, reason = classify(previous.definition if previous else None, definition)
            if (
                previous
                and previous.key.numbers[0] == key.numbers[0]
                and compatibility not in {"backward", "full"}
            ):
                raise InvalidValue(
                    f"A same-major version must accept earlier payloads ({compatibility}). {reason}"
                )
            version = RegisteredType(
                key=key,
                definition=definition,
                revision=1 if base is None else base.revision + 1,
                compatibility=compatibility,
                reason=reason,
            )
            await self._save(
                unit, ctx, version, base.identifier if base else self.policy.ids.new("typ")
            )
            return JsonObject(version.model_dump(mode="json"))

        arguments = JsonObject(
            {
                "key": key.model_dump(),
                "definition_digest": digest(definition.model_dump(mode="json")),
            }
        )
        result = await self.policy.change(
            ctx, "admin.type.register", tenant_ref(key.tenant), arguments, save
        )
        return RegisteredType.model_validate_json(canonical_json(result.unpack()))
