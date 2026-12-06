"""Tenant-scoped package manifests with exactly one erasable copy of each segment."""

import json

from sqlalchemy import and_, insert, select

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import (
    EAIEFError,
    InvalidValue,
    MissingRecord,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.refs import Ref
from eaief.model import ContextPackage
from eaief.model.context_address import content_address, context_ref, lineage
from eaief.ports.source_manifest import byte_address

from .connection import Scope
from .schema import context_indexes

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

    async def get(self, ref: Ref) -> ContextPackage:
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
                for pos, (meta, body) in enumerate(zip(document["items"], bodies, strict=True)):
                    if (pos, meta["object_ref"]["id"], meta["evidence"]["id"]) != (
                        body["position"],
                        body["source_object"],
                        body["evidence"],
                    ) or body["erased"]:
                        raise ValueError
                    meta["text"] = body["body"].decode()
                raw = canonical_json(document)
                package = ContextPackage.model_validate_json(raw)
                if (
                    context_ref(package) == ref
                    and package.destination
                    and package.stage
                    and row["lineage"] == lineage(package.task, package.stage, package.destination)
                    and byte_address(raw) == row["wire_digest"]
                    and package.content_digest == row["content_digest"] == content_address(package)
                ):
                    return package
            except (EAIEFError, KeyError, ValueError, TypeError, AttributeError):
                pass
            raise StorageIntegrity("The stored context failed digest verification.")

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
            return (await self.scope.db.execute(query)).first() is not None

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
