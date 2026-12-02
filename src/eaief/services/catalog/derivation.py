"""Transactional derivation from WP-05 notices and pinned, registered input types."""

import json
from typing import cast

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import (
    Evidence,
    InformationObject,
    JsonObject,
    PolicyDecision,
    RevisionNotice,
    Snapshot,
    Source,
)
from eaief.model.base import Instant
from eaief.model.payloads import SOURCE_DOCUMENT, validate_instance
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import CatalogueData, PendingNotice, catalogue_data
from eaief.ports.source_manifest import ManifestEntry, byte_address
from eaief.ports.source_storage import TransactionalBlobReader, source_data
from eaief.services.registry import RegisteredType, TypeKey
from eaief.services.registry.catalog import record_validation
from eaief.services.registry.catalog import resolve as resolve_type
from eaief.services.sources import Sources

from .bindings import Binding, make_evidence


def binding_key(source: Ref, type_key: TypeKey) -> str:
    return digest([source.id, type_key.model_dump(mode="json")])


class Derivation:
    """Register immutable bindings and consume a bounded batch with an independent position per stream."""

    def __init__(self, sources: Sources) -> None:
        self.sources = sources
        self.policy = sources.policy

    async def register_binding(self, ctx: RequestContext, source: Ref, spec: Binding) -> None:
        """Bind one source to an exact tenant type. A different declaration needs a different version."""
        declaration = JsonObject(spec.model_dump(mode="json"))

        async def register(unit: SecurityUnit) -> JsonObject:
            if spec.type_key.tenant != ctx.tenant:
                raise InvalidValue("A binding requires a local type definition.")
            await (await unit.repository(Source)).get(source)
            definition = await resolve_type(unit, spec.type_key)
            spec.check(definition.definition)
            data = await catalogue_data(unit)
            key = binding_key(source, spec.type_key)
            old = await data.binding(key)
            if old is not None and old != declaration:
                raise StorageConflict("A registered catalogue binding is immutable.")
            if old is None:
                await data.add_binding(key, declaration)
                await record_validation(
                    unit, self.policy, ctx, source, "Registered catalogue binding " + key
                )
            return JsonObject({"binding": key})

        await self.policy.change(
            ctx, "admin.catalogue.binding.register", source, declaration, register
        )

    async def _raw(self, ctx: RequestContext, unit: SecurityUnit, obj: InformationObject) -> bytes:
        provenance = obj.provenance
        data = await source_data(unit)
        header = await data.get("source_views", provenance.source.id, provenance.snapshot.id)
        stored = await data.get(
            "source_entries",
            provenance.source.id + "/" + provenance.snapshot.id,
            provenance.locator,
        )
        decision = await (await unit.repository(PolicyDecision)).get(provenance.access_decision)
        if header is None or stored is None:
            raise StorageIntegrity("The catalogue witness has no pinned source entry.")
        snapshot = Snapshot.model_validate_json(canonical_json(header.unpack().get("snapshot")))
        if (
            snapshot.id != provenance.snapshot.id
            or snapshot.revision != provenance.snapshot.revision
            or snapshot.tenant != ctx.tenant
            or snapshot.source.id != provenance.source.id
            or decision.effect == "deny"
            or decision.resource != provenance.source
            or decision.action not in {"source.ingest", "admin.quarantine.release"}
        ):
            raise StorageIntegrity(
                "The catalogue witness does not resolve to its permitted snapshot."
            )
        entry = ManifestEntry.from_document(stored)
        if (
            entry.refusal is not None
            or entry.locator != provenance.locator
            or entry.content_digest != provenance.content_digest
        ):
            raise StorageIntegrity("The catalogue witness does not match its pinned source entry.")
        blobs = self.sources.archive.blobs
        raw = (
            await blobs.get_in_unit(ctx, unit, provenance.content_digest)
            if isinstance(blobs, TransactionalBlobReader)
            else await blobs.get(ctx, provenance.content_digest)
        )
        if byte_address(raw) != provenance.content_digest or len(raw) != entry.size:
            raise StorageIntegrity("The catalogue witness bytes failed verification.")
        return raw

    def _observations(
        self,
        ctx: RequestContext,
        raw: bytes,
        spec: Binding,
        definition: RegisteredType,
        obj: InformationObject,
        ref: Ref,
        source: Source,
        now: Instant,
    ) -> tuple[Evidence, ...] | None:
        if spec.input == "payload":
            if (obj.payload.type_id, obj.payload.type_revision) != (
                spec.type_key.name,
                definition.revision,
            ):
                return None
            members: list[JsonValue] = [obj.payload.content.unpack()]
        else:
            media = obj.payload.content.unpack().get("media_type")
            if (
                obj.payload.type_id != SOURCE_DOCUMENT
                or not isinstance(media, str)
                or media.partition(";")[0].strip().lower() != "application/json"
            ):
                return None
            try:
                value: JsonValue = json.loads(raw)
            except (ValueError, UnicodeError, RecursionError):
                raise InvalidValue("Invalid JSON catalogue input.") from None
            if spec.input == "json_array":
                if not isinstance(value, list):
                    raise InvalidValue("The binding requires an array of records.")
                members = value
            else:
                members = [value]
        result = []
        for index, fields in enumerate(members):
            validate_instance(definition.definition.payload_schema, fields)
            if not isinstance(fields, dict):
                raise InvalidValue("A catalogue binding requires object records.")
            locator = obj.provenance.locator
            if spec.input == "json_array":
                locator += f"#/{index}"
            result.append(
                make_evidence(
                    spec,
                    fields,
                    obj,
                    ref,
                    source.authority,
                    self.policy.ids.new("evd"),
                    ctx.principal,
                    now,
                    locator,
                )
            )
        return tuple(result)

    async def _close(
        self,
        ctx: RequestContext,
        unit: SecurityUnit,
        data: CatalogueData,
        key: str,
        obj: InformationObject,
        now: Instant,
    ) -> None:
        repo = await unit.repository(Evidence)
        for identifier in await data.open_evidence(key, obj.id):
            old = await repo.get(Ref("evidence", identifier, 1, ctx.tenant))
            await data.close_evidence(key, identifier, now)
            fields = old.model_dump(mode="json", exclude={"digest"})
            fields["validity"]["superseded_at"] = now.isoformat()
            fields.update(revision=2, created_at=now.isoformat(), created_by=ctx.principal)
            closed = Evidence.model_validate_json(canonical_json(fields))
            await repo.append(closed, 1)
            await record_validation(
                unit,
                self.policy,
                ctx,
                Ref("evidence", identifier, 2, ctx.tenant),
                "Closed the evidence recorded period.",
            )

    async def _consume(
        self,
        ctx: RequestContext,
        unit: SecurityUnit,
        data: CatalogueData,
        key: str,
        notice: PendingNotice,
        source: Ref,
        spec: Binding,
        definition: RegisteredType,
    ) -> bool:
        event = notice.event
        if event.type != "eaief.information.validated.v1" or not isinstance(
            event.data, RevisionNotice
        ):
            return notice.withheld
        ref = event.data.record
        obj = await (await unit.repository(InformationObject)).get(ref)
        if obj.provenance.source.id != source.id:
            return notice.withheld
        now = self.policy.clock.now()
        if obj.lifecycle_status == "revoked":
            if event.source == "urn:eaief:ingestion" and event.data.reason.startswith(
                "Source quarantine: "
            ):
                return True
            await self._close(ctx, unit, data, key, obj, now)
            return False
        registered = await (await unit.repository(Source)).get(obj.provenance.source)
        raw = await self._raw(ctx, unit, obj)
        try:
            observations = self._observations(ctx, raw, spec, definition, obj, ref, registered, now)
        except InvalidValue:
            # A malformed replacement cannot keep a previously valid fact in service.
            return True
        if observations is None:
            return True
        await self._close(ctx, unit, data, key, obj, now)
        for evidence in observations:
            await (await unit.repository(Evidence)).append(evidence, 0)
            await data.add_evidence(key, evidence)
            await record_validation(
                unit,
                self.policy,
                ctx,
                Ref("evidence", evidence.id, 1, ctx.tenant),
                "Derived evidence from its pinned information revision.",
            )
        return False

    async def derive(
        self, ctx: RequestContext, source: Ref, type_key: TypeKey, limit: int = 100
    ) -> int:
        """Advance at most one notice per object per batch. A failed batch leaves every position unchanged."""
        arguments = JsonObject({"type": type_key.model_dump(mode="json"), "limit": limit})

        async def apply(unit: SecurityUnit) -> JsonObject:
            if type(limit) is not int or not 1 <= limit <= 1000 or type_key.tenant != ctx.tenant:
                raise InvalidValue("Choose a local binding and a batch limit between 1 and 1000.")
            await (await unit.repository(Source)).get(source)
            data = await catalogue_data(unit)
            key = binding_key(source, type_key)
            declaration = await data.binding(key)
            if declaration is None:
                raise MissingRecord("Catalogue binding unavailable.")
            spec = Binding.model_validate_json(canonical_json(declaration.unpack()))
            definition = await resolve_type(unit, type_key)
            batch = await data.pending(key, limit)
            for notice in batch:
                withheld = await self._consume(
                    ctx, unit, data, key, notice, source, spec, definition
                )
                await data.advance(key, notice, withheld)
            if batch:
                await record_validation(
                    unit,
                    self.policy,
                    ctx,
                    source,
                    "Committed a catalogue derivation batch for " + key,
                )
            return JsonObject({"processed": len(batch)})

        result = await self.policy.change(ctx, "admin.catalogue.derive", source, arguments, apply)
        return cast(int, result.unpack()["processed"])
