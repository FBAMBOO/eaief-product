"""Security state scoped to the existing storage connection and tenant writer."""

import json

from sqlalchemy import Insert, Update, and_, insert, select, update

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import MissingRecord, StorageIntegrity
from eaief.model import JsonObject
from eaief.model.policy import epoch
from eaief.ports.security import SecurityState

from .connection import Scope
from .schema import policy_bundles, security_state


class SQLSecurity(SecurityState):
    """Read content-addressed revisions and mutable bindings on one tenant transaction."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    async def bundle(self, address: str) -> JsonObject:
        with self.scope.operation():
            raw = await self.scope.db.scalar(
                select(policy_bundles.c.document).where(
                    policy_bundles.c.tenant == self.scope.tenant,
                    policy_bundles.c.address == address,
                )
            )
            if raw is None:
                raise MissingRecord("Policy revision unavailable.")
            document = JsonObject(json.loads(raw))
            if epoch(document) != address:
                raise StorageIntegrity("Policy content does not match its address.")
            return document

    async def save_bundle(self, document: JsonObject) -> str:
        with self.scope.operation(write=True):
            address = epoch(document)
            try:
                await self.bundle(address)
            except MissingRecord:
                await self.scope.db.execute(
                    insert(policy_bundles).values(
                        tenant=self.scope.tenant,
                        address=address,
                        document=canonical_json(document.unpack()),
                    )
                )
            return address

    async def get(self, namespace: str, key: str) -> JsonObject | None:
        with self.scope.operation():
            raw = await self.scope.db.scalar(
                select(security_state.c.document).where(
                    security_state.c.tenant == self.scope.tenant,
                    security_state.c.namespace == namespace,
                    security_state.c.key == key,
                )
            )
            return None if raw is None else JsonObject(json.loads(raw))

    async def put(self, namespace: str, key: str, value: JsonObject) -> None:
        with self.scope.operation(write=True):
            identity = dict(tenant=self.scope.tenant, namespace=namespace, key=key)
            statement: Insert | Update
            if await self.get(namespace, key) is None:
                statement = insert(security_state).values(**identity)
            else:
                statement = update(security_state).where(
                    and_(*(security_state.c[name] == item for name, item in identity.items()))
                )
            await self.scope.db.execute(statement.values(document=canonical_json(value.unpack())))
