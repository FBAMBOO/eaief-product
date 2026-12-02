"""Source indexes bound to the same connection and tenant writer as revision and outbox writes."""

import json
import re
from typing import TYPE_CHECKING

from sqlalchemy import and_, insert, select, update

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageIntegrity
from eaief.model import JsonObject
from eaief.ports.source_manifest import byte_address
from eaief.ports.source_storage import Collection
from eaief.ports.storage import UnitOfWork, transaction

from .connection import Scope
from .schema import source_indexes

if TYPE_CHECKING:
    from . import SQLStore


class SQLSourceData:
    """Access only the named source indexes in this unit of work."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    def _identity(self, collection: Collection, owner: str, key: str) -> dict[str, str]:
        identity = {"tenant": self.scope.tenant, "owner": owner, "key": key}
        if collection == "source_entries":
            identity["key_digest"] = byte_address(key.encode("utf-8"))
        return identity

    async def get(self, collection: Collection, owner: str, key: str) -> JsonObject | None:
        with self.scope.operation():
            table = source_indexes[collection]
            raw = await self.scope.db.scalar(
                select(table.c.document).filter_by(**self._identity(collection, owner, key))
            )
            return None if raw is None else JsonObject(json.loads(raw))

    async def put(self, collection: Collection, owner: str, key: str, value: JsonObject) -> None:
        with self.scope.operation(write=True):
            table = source_indexes[collection]
            identity = self._identity(collection, owner, key)
            query = and_(*(table.c[k] == v for k, v in identity.items()))
            raw = canonical_json(value.unpack())
            existing = await self.scope.db.scalar(select(table.c.document).where(query))
            if existing is None:
                await self.scope.db.execute(insert(table).values(**identity, document=raw))
            elif existing != raw:
                await self.scope.db.execute(update(table).where(query).values(document=raw))

    async def page(
        self, collection: Collection, owner: str, after: str, limit: int
    ) -> dict[str, JsonObject]:
        with self.scope.operation():
            table = source_indexes[collection]
            order = table.c.key.collate(
                "C" if self.scope.db.dialect.name == "postgresql" else "BINARY"
            )
            rows = await self.scope.db.execute(
                select(table.c.key, table.c.document)
                .where(table.c.tenant == self.scope.tenant, table.c.owner == owner, order > after)
                .order_by(order)
                .limit(limit)
            )
            return {key: JsonObject(json.loads(raw)) for key, raw in rows}


class SQLBlobStore:
    """A durable BlobStore in the configured database, separate from manifest transactions."""

    def __init__(self, store: "SQLStore") -> None:
        self.store = store

    async def put(self, context: RequestContext, content: bytes) -> str:
        address = byte_address(content)
        async with transaction(self.store, context) as unit:
            scope = unit.scope
            with scope.operation(write=True):
                table = source_indexes["source_blobs"]
                identity = dict(tenant=context.tenant, owner="sha256", key=address)
                query = select(table.c.document).filter_by(**identity)
                existing = await scope.db.scalar(query)
                if existing is None:
                    await scope.db.execute(insert(table).values(**identity, document=content))
                elif existing != content:
                    raise StorageIntegrity("Stored bytes disagree with their address.")
        return address

    async def get(self, context: RequestContext, address: str) -> bytes:
        async with transaction(self.store, context, False) as unit:
            return await self.get_in_unit(context, unit, address)

    async def get_in_unit(self, context: RequestContext, unit: UnitOfWork, address: str) -> bytes:
        """Verify bytes without acquiring a second tenant lock while a projection writer is active."""
        from . import SQLUnit

        if (
            not isinstance(unit, SQLUnit)
            or unit.scope.db.engine is not self.store.engine
            or unit.scope.tenant != context.tenant
        ):
            raise InvalidValue("Blob lookup requires this store's transaction and tenant.")
        if not re.fullmatch("sha256:[0-9a-f]{64}", address):
            raise InvalidValue("Invalid blob address.")
        scope = unit.scope
        with scope.operation():
            table = source_indexes["source_blobs"]
            raw = await scope.db.scalar(
                select(table.c.document).filter_by(
                    tenant=context.tenant, owner="sha256", key=address
                )
            )
            if raw is None:
                raise MissingRecord("Blob unavailable.")
            data = bytes(raw)
            if byte_address(data) != address:
                raise StorageIntegrity("Stored bytes disagree with their address.")
            return data
