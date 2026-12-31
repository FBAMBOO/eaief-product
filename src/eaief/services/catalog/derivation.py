"""Transactional derivation from WP-05 notices and pinned, registered input types."""

import json
from dataclasses import dataclass
from typing import cast

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import (
    AuthorityScope,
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
from eaief.ports.catalogue_storage import (
    ENTITY_CANDIDATES,
    CatalogueData,
    PendingNotice,
    catalogue_data,
)
from eaief.ports.source_manifest import ManifestEntry, byte_address
from eaief.ports.source_storage import TransactionalBlobReader, source_data
from eaief.services.registry import RegisteredType, TypeKey
from eaief.services.registry.catalog import record_validation, tenant_ref
from eaief.services.registry.catalog import resolve as resolve_type
from eaief.services.sources import Sources

from .bindings import Binding, make_evidence
from .conflicts import project_conflicts
from .governance import SubjectKey, project, remember
from .semantic import SemanticModel


def binding_key(source: Ref, type_key: TypeKey) -> str:
    return digest([source.id, type_key.model_dump(mode="json")])


@dataclass(frozen=True)
class RegisteredMember:
    binding: Binding
    definition: RegisteredType
    fields: JsonObject
    authority: AuthorityScope


class Derivation:
    """Register immutable bindings and consume a bounded batch with an independent position per stream."""

    def __init__(self, sources: Sources) -> None:
        self.sources = sources
        self.policy = sources.policy

    async def register_binding(self, ctx: RequestContext, source: Ref, spec: Binding) -> None:
        """Bind one source to an exact tenant type. A different declaration needs a different version."""
        declaration = JsonObject(spec.model_dump(mode="json"))

        async def register(unit: SecurityUnit) -> JsonObject:
            return await self._bind(unit, ctx, source, spec)

        await self.policy.change(
            ctx, "admin.catalogue.binding.register", source, declaration, register
        )

    async def _bind(
        self, unit: SecurityUnit, ctx: RequestContext, source: Ref, spec: Binding
    ) -> JsonObject:
        declaration = JsonObject(spec.model_dump(mode="json"))
        if spec.type_key.tenant != ctx.tenant:
            raise InvalidValue("A binding requires a local type definition.")
        registered = await (await unit.repository(Source)).get(source)
        if spec.input == "semantic_model" and registered.connector != "filesystem":
            raise InvalidValue("A semantic model requires a registered local filesystem source.")
        definition = await resolve_type(unit, spec.type_key)
        spec.check(definition.definition)
        data = await catalogue_data(unit)
        key = binding_key(source, spec.type_key)
        old = await data.binding(key)
        if old is not None and Binding.model_validate_json(canonical_json(old.unpack())) != spec:
            raise StorageConflict("A registered catalogue binding is immutable.")
        if old is None:
            await data.add_binding(key, declaration)
            await record_validation(
                unit, self.policy, ctx, source, "Registered catalogue binding " + key
            )
        return JsonObject({"binding": key})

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

    @staticmethod
    def _members(
        raw: bytes, spec: Binding, definition: RegisteredType, obj: InformationObject
    ) -> list[tuple[str, dict[str, JsonValue]]] | None:
        group = ""
        if spec.input == "semantic_model":
            if obj.provenance.locator != spec.locator:
                return None
            model = SemanticModel.read(raw)
            group = "definitions" if spec.type_key.name == "eaief.definition" else "relations"
            members: list[JsonValue] = list(
                model.definitions if group == "definitions" else model.relations
            )
        elif spec.input == "payload":
            if (obj.payload.type_id, obj.payload.type_revision) != (
                spec.type_key.name,
                definition.revision,
            ):
                return None
            members = [obj.payload.content.unpack()]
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
            if spec.input == "semantic_model":
                locator += f"#/{group}/{index}"
            result.append((locator, fields))
        return result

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
        members = self._members(raw, spec, definition, obj)
        if members is None:
            return None
        return tuple(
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
            for locator, fields in members
        )

    async def _index_entity(
        self,
        ctx: RequestContext,
        unit: SecurityUnit,
        data: CatalogueData,
        spec: Binding,
        row: Evidence,
    ) -> None:
        """Index a pointer at its original knowledge time, independently of identity standing."""
        value = json.loads(row.conclusion)
        if not isinstance(value, dict) or not isinstance(value.get("local_key"), str):
            # An earlier binding may have selected a different property as its conclusion.
            obj = await (await unit.repository(InformationObject)).get(row.object_ref)
            definition = await resolve_type(unit, spec.type_key)
            members = self._members(await self._raw(ctx, unit, obj), spec, definition, obj)
            value = next(
                (m.get("conclusion") for loc, m in members or () if loc == row.locator), None
            )
            if not isinstance(value, dict) or not isinstance(value.get("local_key"), str):
                raise StorageIntegrity("A registered entity has no local key in its pinned member.")
        key = value["local_key"]
        address = digest(key)
        if not await data.entry_exists(ENTITY_CANDIDATES, address, row.id):
            pointer = SubjectKey(
                name=row.subjects[0], key=key, witness=Ref("evidence", row.id, 1, ctx.tenant)
            )
            await remember(
                data, ENTITY_CANDIDATES, address, row.id, row.validity.recorded_at, pointer
            )

    async def catch_up_entity_candidates(self, ctx: RequestContext, limit: int) -> bool:
        """Process at most limit originals. A new request continues an incomplete tenant batch."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise InvalidValue("Choose a catalogue catch-up batch of one to 1000 witnesses.")

        async def apply(unit: SecurityUnit) -> JsonObject:
            data = await catalogue_data(unit)
            state = await unit.security()
            saved = await state.get("catalogue-index", ENTITY_CANDIDATES)
            progress = saved.unpack() if saved else {}
            if progress.get("complete") is True:
                return JsonObject({"complete": True})
            after = str(progress.get("after", ""))
            identifiers = await data.witness_batch(after, limit)
            for identifier in identifiers:
                declaration = await data.witness_binding(identifier)
                if declaration is None:
                    raise StorageIntegrity("A catalogue witness has no registered binding.")
                spec = Binding.model_validate_json(canonical_json(declaration.unpack()))
                if spec.type_key.name == "eaief.entity":
                    ref = Ref("evidence", identifier, 1, ctx.tenant)
                    row = await (await unit.repository(Evidence)).get(ref)
                    await self._index_entity(ctx, unit, data, spec, row)
            complete = len(identifiers) < limit
            await state.put(
                "catalogue-index",
                ENTITY_CANDIDATES,
                JsonObject(
                    {"complete": complete, "after": identifiers[-1] if identifiers else after}
                ),
            )
            return JsonObject({"complete": complete})

        result = await self.policy.change(
            ctx,
            "admin.catalogue.derive",
            tenant_ref(ctx.tenant),
            JsonObject({"index": ENTITY_CANDIDATES, "limit": limit}),
            apply,
        )
        return result.unpack()["complete"] is True

    async def registered_subjects(
        self,
        ctx: RequestContext,
        unit: SecurityUnit,
        evidence: Evidence,
        obj: InformationObject,
        declaration: JsonObject,
        type_id: str,
        type_revision: int,
    ) -> tuple[str, ...] | None:
        """Recover subject roles from the exact registered member and its pinned original bytes."""
        spec = Binding.model_validate_json(canonical_json(declaration.unpack()))
        if spec.type_key.name != type_id:
            return None
        definition = await resolve_type(unit, spec.type_key)
        if definition.revision != type_revision:
            return None
        fields = await self._bound_fields(ctx, unit, evidence, obj, spec, definition)
        subjects = fields.get(spec.subjects)
        if isinstance(subjects, list) and all(isinstance(x, str) for x in subjects):
            return tuple(x for x in subjects if isinstance(x, str))
        raise StorageIntegrity("A registered catalogue witness lost its bound subject roles.")

    async def _bound_fields(
        self,
        ctx: RequestContext,
        unit: SecurityUnit,
        evidence: Evidence,
        obj: InformationObject,
        spec: Binding,
        definition: RegisteredType,
    ) -> dict[str, JsonValue]:
        members = self._members(await self._raw(ctx, unit, obj), spec, definition, obj)
        for locator, fields in members or ():
            if locator == evidence.locator:
                return fields
        raise StorageIntegrity("A registered catalogue witness lost its bound source member.")

    async def verification_member(
        self, ctx: RequestContext, unit: SecurityUnit, reference: Ref, known: Instant
    ) -> RegisteredMember:
        """Reopen a readable witness and its original typed member at the transaction's time point."""
        from .witnesses import audience, bound_witness

        bound = await bound_witness(unit, await audience(unit, ctx), reference, known)
        declaration = await (await catalogue_data(unit)).witness_binding(reference.id)
        if declaration is None:
            raise MissingRecord("The witness has no registered binding.")
        binding = Binding.model_validate_json(canonical_json(declaration.unpack()))
        registered = await resolve_type(unit, binding.type_key)
        fields = await self._bound_fields(ctx, unit, bound.evidence, bound.obj, binding, registered)
        source = await (await unit.repository(Source)).get(bound.obj.provenance.source)
        return RegisteredMember(binding, registered, JsonObject(fields), source.authority)

    async def _close(
        self,
        ctx: RequestContext,
        unit: SecurityUnit,
        decision: PolicyDecision,
        data: CatalogueData,
        key: str,
        obj: InformationObject,
        now: Instant,
        successors: tuple[Evidence, ...] = (),
    ) -> None:
        for identifier in await data.open_evidence(key, obj.id):
            ref = Ref("evidence", identifier, 1, ctx.tenant)
            old = await (await unit.repository(Evidence)).get(ref)
            superseded = any(
                e.record_status != "withdrawn"
                and (
                    e.predecessor == ref
                    or (e.locator, e.subjects, e.predicate)
                    == (old.locator, old.subjects, old.predicate)
                )
                for e in successors
            )
            await self._close_witness(
                ctx, unit, decision, data, key, ref, now, superseded=superseded
            )

    async def _close_witness(
        self,
        ctx: RequestContext,
        unit: SecurityUnit,
        decision: PolicyDecision,
        data: CatalogueData,
        key: str,
        ref: Ref,
        now: Instant,
        *,
        superseded: bool,
    ) -> None:
        from eaief.services.knowledge.footing import lose
        from eaief.services.knowledge.records import Writer

        repo = await unit.repository(Evidence)
        closed = (await repo.history(ref.id))[-1].validity.superseded_at
        if closed is not None:
            # The index is an older copy than the record (229.40): the record keeps its closing
            # instant, and its loss of standing was told when it was written.
            await data.close_evidence(key, ref.id, closed)
            return
        old = await repo.get(ref)
        # An explicit retry is permitted for a correction at its predecessor's physical tick.
        if old.validity.recorded_at >= self.policy.clock.now():
            raise StorageConflict("Retry the correction after its predecessor's recording instant.")
        await data.close_evidence(key, ref.id, now)
        fields = old.model_dump(mode="json", exclude={"digest"})
        fields["validity"]["superseded_at"] = now.isoformat()
        fields.update(revision=2, created_at=now.isoformat(), created_by=ctx.principal)
        await repo.append(Evidence.model_validate_json(canonical_json(fields)), 1)
        await lose(
            Writer(self.policy, ctx, unit, decision, now),
            ref,
            "superseded" if superseded else "withdrawn",
        )
        await record_validation(
            unit,
            self.policy,
            ctx,
            Ref("evidence", ref.id, 2, ctx.tenant),
            "Closed the evidence recorded period.",
        )

    async def _consume(
        self,
        ctx: RequestContext,
        unit: SecurityUnit,
        decision: PolicyDecision,
        data: CatalogueData,
        key: str,
        notice: PendingNotice,
        source: Ref,
        spec: Binding,
        definition: RegisteredType,
        now: Instant,
        added: list[Evidence],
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
        if obj.lifecycle_status == "revoked":
            if event.source == "urn:eaief:ingestion" and event.data.reason.startswith(
                "Source quarantine: "
            ):
                return True
            await self._close(ctx, unit, decision, data, key, obj, now)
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
        for evidence in observations:
            pred = evidence.predecessor
            if pred is None:
                continue
            if pred.tenant != ctx.tenant or pred.revision != 1:
                raise InvalidValue(
                    "A named predecessor must be a local original evidence revision."
                )
            previous = await (await unit.repository(Evidence)).get(pred)
            if (
                previous.subjects != evidence.subjects
                or previous.predicate != evidence.predicate
                or evidence.predicate not in registered.authority.predicates
                or not set(evidence.subjects) <= set(registered.authority.subjects)
            ):
                raise InvalidValue(
                    "The correction must be authoritative for the exact predecessor claim."
                )
            opened = await data.open_for(pred.id)
            if opened is None:
                raise StorageConflict("The named predecessor is already closed.")
            if opened != (key, obj.id):
                await self._close_witness(
                    ctx,
                    unit,
                    decision,
                    data,
                    opened[0],
                    pred,
                    now,
                    superseded=evidence.record_status != "withdrawn",
                )
        await self._close(ctx, unit, decision, data, key, obj, now, tuple(observations))
        for evidence in observations:
            await (await unit.repository(Evidence)).append(evidence, 0)
            await data.add_evidence(key, evidence)
            if spec.type_key.name == "eaief.entity":
                await self._index_entity(ctx, unit, data, spec, evidence)
            await project(
                unit, data, self.policy, ctx, spec.type_key.name, evidence, obj.provenance.source
            )
            added.append(evidence)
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

        async def apply(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
            return await self._batch(unit, ctx, decision, source, type_key, limit)

        result = await self.policy.change_governed(
            ctx, "admin.catalogue.derive", source, arguments, apply
        )
        return cast(int, result.unpack()["processed"])

    async def _batch(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        decision: PolicyDecision,
        source: Ref,
        type_key: TypeKey,
        limit: int,
    ) -> JsonObject:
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
        if not batch:
            return JsonObject({"processed": 0})
        now = await data.record_time(self.policy.clock.now())
        added: list[Evidence] = []
        for notice in batch:
            withheld = await self._consume(
                ctx, unit, decision, data, key, notice, source, spec, definition, now, added
            )
            await data.advance(key, notice, withheld)
        await project_conflicts(
            unit,
            data,
            self.policy,
            ctx,
            tuple(added),
            now,
            all_claims=bool(added)
            and spec.type_key.name in {"eaief.equivalence", "eaief.definition", "eaief.entity"},
        )
        if batch:
            await record_validation(
                unit,
                self.policy,
                ctx,
                source,
                "Committed a catalogue derivation batch for " + key,
            )
        return JsonObject({"processed": len(batch)})
