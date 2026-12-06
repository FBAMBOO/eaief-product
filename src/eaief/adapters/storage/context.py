"""Tenant-scoped package manifests with exactly one erasable copy of each segment."""

import json
from dataclasses import asdict

from pydantic import JsonValue
from sqlalchemy import JSON, Text, and_, cast, func, insert, select, type_coerce, update
from sqlalchemy.sql.elements import ColumnElement

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import (
    EAIEFError,
    InvalidValue,
    MissingRecord,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.refs import Ref
from eaief.model import ContextItem, ContextPackage, JsonObject
from eaief.model.context_address import content_address, context_ref, lineage
from eaief.ports.context_storage import StoredContext, StoredSegment
from eaief.ports.source_manifest import byte_address

from .connection import Scope
from .schema import context_indexes, revisions, security_state
from .security import SQLSecurity

packages = context_indexes["context_packages"]
items = context_indexes["context_item_texts"]


class SQLContextData:
    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    async def _lookup(self, group: str, content: str | None) -> Ref | None:
        with self.scope.operation():
            query = select(packages.c.identifier, packages.c.revision).where(
                packages.c.tenant == self.scope.tenant, packages.c.lineage == group
            )
            if content is not None:
                query = query.where(packages.c.content_digest == content)
            row = (
                await self.scope.db.execute(query.order_by(packages.c.revision.desc()).limit(1))
            ).first()
            return Ref("context", row.identifier, row.revision, self.scope.tenant) if row else None

    async def head(self, lineage: str) -> Ref | None:
        return await self._lookup(lineage, None)

    async def find(self, lineage: str, content: str) -> Ref | None:
        return await self._lookup(lineage, content)

    async def append(self, package: ContextPackage) -> None:
        with self.scope.operation(write=True):
            if (
                package.tenant != self.scope.tenant
                or not package.stage
                or not package.destination
                or package.content_digest != content_address(package)
            ):
                raise InvalidValue("A complete, locally addressed projection is required.")
            group = lineage(package.task, package.stage, package.destination)
            previous = await self.head(group)
            if (
                package.predecessor != previous
                or package.revision != (previous.revision + 1 if previous else 1)
                or (previous and package.id != previous.id)
            ):
                raise StorageConflict("The context lineage changed.")
            document = package.model_dump(mode="json")
            wire_digest = byte_address(canonical_json(document))
            key = dict(tenant=package.tenant, identifier=package.id, revision=package.revision)
            bodies = []
            for index, item in enumerate(package.items):
                if item.object_ref is None:
                    raise InvalidValue("A context item requires its source revision.")
                text = document["items"][index].pop("text")
                bodies.append(
                    dict(
                        **key,
                        position=index,
                        source_object=item.object_ref.id,
                        evidence=item.evidence.id,
                        body=text.encode(),
                        erased=False,
                    )
                )
            await self.scope.db.execute(
                insert(packages).values(
                    **key,
                    lineage=group,
                    content_digest=package.content_digest,
                    wire_digest=wire_digest,
                    manifest=canonical_json(document),
                )
            )
            if bodies:
                await self.scope.db.execute(insert(items), bodies)
            await self._seal(context_ref(package), document, package)

    async def _seal(self, ref: Ref, manifest: JsonValue, package: ContextPackage) -> None:
        # Retain independently checkable commitments after destroying any one body.
        seal = JsonObject(
            {
                "manifest": digest(manifest),
                "wire": byte_address(canonical_json(package.model_dump(mode="json"))),
                "bodies": [byte_address(i.text.encode()) for i in package.items],
            }
        )
        await SQLSecurity(self.scope).put("context-integrity", digest(asdict(ref)), seal)

    async def get(self, ref: Ref) -> ContextPackage:
        stored = await self.snapshot(ref)
        if stored.complete is None:
            raise MissingRecord("The package contains erased evidence.")
        return stored.complete

    async def snapshot(self, ref: Ref) -> StoredContext:
        with self.scope.operation():
            if ref.kind != "context" or ref.tenant != self.scope.tenant:
                raise MissingRecord("Context unavailable.")
            predicate = and_(
                packages.c.tenant == ref.tenant,
                packages.c.identifier == ref.id,
                packages.c.revision == ref.revision,
            )
            row = (
                (await self.scope.db.execute(select(packages).where(predicate)))
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise MissingRecord("Context unavailable.")
            bodies = (
                (
                    await self.scope.db.execute(
                        select(items)
                        .where(
                            items.c.tenant == ref.tenant,
                            items.c.identifier == ref.id,
                            items.c.revision == ref.revision,
                        )
                        .order_by(items.c.position)
                    )
                )
                .mappings()
                .all()
            )
            try:
                document = json.loads(row["manifest"])
                if canonical_json(document) != row["manifest"]:
                    raise ValueError
                seal = await SQLSecurity(self.scope).get("context-integrity", digest(asdict(ref)))
                proof = seal.unpack() if seal else {}
                if seal and (
                    proof.get("manifest") != digest(document)
                    or proof.get("wire") != row["wire_digest"]
                ):
                    raise ValueError
                hashes = proof.get("bodies") if seal else [None] * len(bodies)
                if not isinstance(hashes, list):
                    raise ValueError
                header = JsonObject(
                    {key: value for key, value in document.items() if key != "items"}
                )
                task = Ref(**document["task"])
                if (
                    (document["id"], document["revision"], document["tenant"])
                    != (ref.id, ref.revision, ref.tenant)
                    or row["lineage"]
                    != lineage(task, document["stage"], Ref(**document["destination"]))
                    or document["content_digest"] != row["content_digest"]
                ):
                    raise ValueError
                segments = []
                for pos, (meta, body, original_hash) in enumerate(
                    zip(document["items"], bodies, hashes, strict=True)
                ):
                    if (pos, meta["object_ref"]["id"], meta["evidence"]["id"]) != (
                        body["position"],
                        body["source_object"],
                        body["evidence"],
                    ):
                        raise ValueError
                    value = body["body"]
                    item = None
                    if body["erased"]:
                        if value is not None or not isinstance(original_hash, str):
                            raise ValueError
                        address = original_hash
                    else:
                        if not isinstance(value, bytes):
                            raise ValueError
                        address = byte_address(value)
                        if seal and address != original_hash:
                            raise ValueError
                        meta["text"] = value.decode()
                        item = ContextItem.model_validate_json(canonical_json(meta))
                    segments.append(
                        StoredSegment(
                            Ref(**meta["evidence"]),
                            Ref(**meta["object_ref"]),
                            meta["locator"],
                            address,
                            item,
                            tuple(meta["compression"]),
                            meta["pinned"],
                        )
                    )
                package = None
                if all(segment.item is not None for segment in segments):
                    raw = canonical_json(document)
                    package = ContextPackage.model_validate_json(raw)
                    if byte_address(raw) != row[
                        "wire_digest"
                    ] or package.content_digest != content_address(package):
                        raise ValueError
                return StoredContext(ref, task, header, tuple(segments), package)
            except (EAIEFError, KeyError, ValueError, TypeError, AttributeError):
                pass
            raise StorageIntegrity("The stored context failed digest verification.")

    def _json(self, column: ColumnElement[bytes]) -> ColumnElement[object]:
        if self.scope.db.dialect.name == "postgresql":
            return cast(func.convert_from(column, "UTF8"), JSON)
        return type_coerce(cast(column, Text), JSON)

    async def versions(self, task: Ref) -> tuple[Ref, ...]:
        with self.scope.operation():
            if task.kind != "task" or task.tenant != self.scope.tenant:
                return ()
            target = self._json(packages.c.manifest)["task"]
            query = (
                select(packages.c.identifier, packages.c.revision)
                .where(
                    packages.c.tenant == task.tenant,
                    target["id"].as_string() == task.id,
                    target["revision"].as_integer() == task.revision,
                )
                .order_by(packages.c.identifier, packages.c.revision)
            )
            return tuple(
                Ref("context", r.identifier, r.revision, task.tenant)
                for r in await self.scope.db.execute(query)
            )

    async def dependents(self, cause: Ref) -> tuple[Ref, ...]:
        with self.scope.operation():
            if cause.tenant != self.scope.tenant:
                raise MissingRecord("Context dependency unavailable.")
            # The reverse bindings include manifest-only omissions and the registered source.
            query = select(security_state.c.document).where(
                security_state.c.tenant == cause.tenant,
                security_state.c.namespace == f"context-dependency/{cause.kind}/{cause.id}",
            )
            result = {Ref(**json.loads(raw)) for raw in await self.scope.db.scalars(query)}
            if cause.kind in ("information", "evidence"):
                column = items.c.source_object if cause.kind == "information" else items.c.evidence
                indexed = (
                    select(items.c.identifier, items.c.revision)
                    .where(items.c.tenant == cause.tenant, column == cause.id)
                    .distinct()
                )
                result.update(
                    Ref("context", r.identifier, r.revision, cause.tenant)
                    for r in await self.scope.db.execute(indexed)
                )
            return tuple(sorted(result, key=lambda r: (r.id, r.revision)))

    async def erase(self, source_object: Ref) -> None:
        with self.scope.operation(write=True):
            if source_object.kind != "information" or source_object.tenant != self.scope.tenant:
                raise InvalidValue("Erasure requires a local source object.")
            for ref in await self.dependents(source_object):
                snapshot = await self.snapshot(ref)
                if (
                    snapshot.complete
                    and await SQLSecurity(self.scope).get("context-integrity", digest(asdict(ref)))
                    is None
                ):
                    raw = snapshot.complete.model_dump(mode="json")
                    for item in raw["items"]:
                        del item["text"]
                    await self._seal(ref, raw, snapshot.complete)
            await self.scope.db.execute(
                update(items)
                .where(
                    items.c.tenant == source_object.tenant,
                    items.c.source_object == source_object.id,
                    items.c.erased.is_(False),
                )
                .values(body=None, erased=True)
            )

    async def inputs(self, package: Ref) -> tuple[tuple[Ref, Ref], ...]:
        with self.scope.operation():
            if package.tenant != self.scope.tenant or package.kind != "context":
                raise MissingRecord("Context unavailable.")
            records, obs = revisions.alias("inputs"), revisions.alias("observations")
            target = self._json(records.c.wire)["context"]
            observed = self._json(obs.c.wire)["input_record"]
            query = (
                select(
                    records.c.identifier,
                    records.c.revision,
                    obs.c.identifier,
                    func.max(obs.c.revision),
                )
                .select_from(
                    records.join(
                        obs,
                        and_(
                            obs.c.tenant == records.c.tenant,
                            obs.c.model == "ModelObservation",
                            observed["id"].as_string() == records.c.identifier,
                            observed["revision"].as_integer() == records.c.revision,
                        ),
                    )
                )
                .where(
                    records.c.tenant == package.tenant,
                    records.c.model == "ModelInputRecord",
                    target["id"].as_string() == package.id,
                    target["revision"].as_integer() == package.revision,
                )
                .group_by(records.c.identifier, records.c.revision, obs.c.identifier)
                .order_by(records.c.identifier, obs.c.identifier)
            )
            return tuple(
                (
                    Ref("other_registered", rid, rr, package.tenant),
                    Ref("model_observation", oid, rev, package.tenant),
                )
                for rid, rr, oid, rev in await self.scope.db.execute(query)
            )

    async def erased(self, ref: Ref) -> bool:
        with self.scope.operation():
            if ref.kind != "context" or ref.tenant != self.scope.tenant:
                raise MissingRecord("Context unavailable.")
            query = (
                select(items.c.position)
                .where(
                    items.c.tenant == ref.tenant,
                    items.c.identifier == ref.id,
                    items.c.revision == ref.revision,
                    items.c.erased.is_(True),
                )
                .limit(1)
            )
            if (await self.scope.db.execute(query)).first() is None:
                return False
            return (await self.snapshot(ref)).complete is None

    async def task(self, ref: Ref) -> Ref:
        with self.scope.operation():
            if ref.kind != "context" or ref.tenant != self.scope.tenant:
                raise MissingRecord("Context unavailable.")
            raw = await self.scope.db.scalar(
                select(packages.c.manifest).where(
                    packages.c.tenant == ref.tenant,
                    packages.c.identifier == ref.id,
                    packages.c.revision == ref.revision,
                )
            )
            if raw is None:
                raise MissingRecord("Context unavailable.")
            try:
                return Ref(**json.loads(raw)["task"])
            except (KeyError, ValueError, TypeError, EAIEFError):
                raise StorageIntegrity("The context task identity is unreadable.") from None
