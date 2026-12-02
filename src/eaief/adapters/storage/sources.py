"""Source indexes bound to the same connection and tenant writer as revision and outbox writes."""

import json

from sqlalchemy import and_, insert, select, update

from eaief.kernel.canonical import canonical_json
from eaief.model import JsonObject
from eaief.ports.source_storage import Collection

from .connection import Scope
from .schema import source_indexes


class SQLSourceData:
    """Access only the named source indexes in this unit of work."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    async def get(self, collection: Collection, owner: str, key: str) -> JsonObject | None:
        with self.scope.operation():
            table = source_indexes[collection]
            raw = await self.scope.db.scalar(
                select(table.c.document).where(
                    table.c.tenant == self.scope.tenant, table.c.owner == owner, table.c.key == key
                )
            )
            return None if raw is None else JsonObject(json.loads(raw))

    async def put(self, collection: Collection, owner: str, key: str, value: JsonObject) -> None:
        with self.scope.operation(write=True):
            table = source_indexes[collection]
            identity = {"tenant": self.scope.tenant, "owner": owner, "key": key}
            query = and_(*(table.c[k] == v for k, v in identity.items()))
            raw = canonical_json(value.unpack())
            existing = await self.scope.db.scalar(select(table.c.document).where(query))
            if existing is None:
                await self.scope.db.execute(insert(table).values(**identity, document=raw))
            elif existing != raw:
                await self.scope.db.execute(update(table).where(query).values(document=raw))
