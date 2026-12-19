"""Idempotent effects and fenced leases, serialized by the owning write transaction."""

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import cast

from pydantic import JsonValue
from sqlalchemy import insert, select, update

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.clock import as_utc
from eaief.kernel.context import Attribute
from eaief.kernel.errors import EAIEFError, InvalidValue, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import Command, IdempotencyEntry, Lease
from eaief.ports.storage import Idempotency, Leases

from .connection import Scope
from .schema import bindings, leases


class RequestBindings(Idempotency):
    """Operation- and tenant-scoped replay bindings for complete immutable commands."""

    def __init__(self, scope: Scope, operation: str) -> None:
        if not operation.strip():
            raise InvalidValue("An idempotent operation needs a name.")
        self.scope = scope
        self.operation = operation

    async def lookup(self, key: str) -> IdempotencyEntry | None:
        with self.scope.operation():
            query = select(bindings).where(
                bindings.c.tenant == self.scope.tenant,
                bindings.c.operation == self.operation,
                bindings.c.key == key,
            )
            row = (await self.scope.db.execute(query)).mappings().one_or_none()
            if row is None:
                return None
            try:
                entry = IdempotencyEntry.model_validate_json(row["wire"])
                if (entry.key, entry.fingerprint, entry.result.tenant) == (
                    key,
                    row["fingerprint"],
                    self.scope.tenant,
                ):
                    if row["wire_digest"] == digest(entry.model_dump(mode="json")):
                        return entry
            except EAIEFError:
                pass
            raise StorageIntegrity("Invalid stored idempotency binding.")

    async def bind(self, entry: IdempotencyEntry) -> None:
        with self.scope.operation(write=True):
            if entry.result.tenant != self.scope.tenant:
                raise InvalidValue("A response must belong to the requesting tenant.")
            prior = await self.lookup(entry.key)
            if prior is None:
                await self.scope.db.execute(
                    insert(bindings).values(
                        tenant=self.scope.tenant,
                        operation=self.operation,
                        key=entry.key,
                        fingerprint=entry.fingerprint,
                        wire_digest=digest(entry.model_dump(mode="json")),
                        wire=canonical_json(entry.model_dump(mode="json")),
                    )
                )
            elif prior != entry:
                raise StorageConflict("The request key already has a different binding.")

    async def execute(self, command: Command, effect: Callable[[], Awaitable[Ref]]) -> Ref:
        with self.scope.operation(write=True):
            ctx = self.scope.context
            if command.tenant != ctx.tenant:
                raise InvalidValue("The command must belong to this tenant.")
            # Transport correlations can change on replay. Bind the whole command and caller authority.
            fingerprint = digest(
                {
                    "command": command.model_dump(mode="json", by_alias=True),
                    "operation": self.operation,
                    "principal": ctx.principal,
                    "roles": [role for role in sorted(ctx.roles)],
                    "purpose": ctx.purpose,
                    "mode": ctx.control_mode.value,
                    "attributes": attribute_json(ctx.attributes),
                }
            )
            prior = await self.lookup(command.idempotency_key)
            if prior is not None:
                if prior.fingerprint != fingerprint:
                    raise StorageConflict("The key was used for a different request.")
                return prior.result
            try:
                result = await effect()
            except BaseException:
                self.scope.failed = True
                raise
            await self.bind(
                IdempotencyEntry(
                    key=command.idempotency_key, fingerprint=fingerprint, result=result
                )
            )
            return result


def attribute_json(value: Attribute) -> JsonValue:
    """Convert frozen request attributes to the canonicalizer's JSON tree."""
    if isinstance(value, Mapping):
        return {key: attribute_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [attribute_json(item) for item in value]
    return cast(JsonValue, value)


class FencedLeases(Leases):
    """Keep the last fence across expiration and release for each complete resource identity."""

    def __init__(self, scope: Scope, namespace: str = "resource") -> None:
        self.scope = scope
        self.namespace = namespace

    def _key(self, resource: Ref) -> dict[str, str | int]:
        if resource.tenant != self.scope.tenant:
            raise InvalidValue("The lease resource is outside this tenant.")
        return dict(
            tenant=self.scope.tenant,
            namespace=self.namespace,
            kind=resource.kind,
            identifier=resource.id,
            revision=resource.revision,
        )

    async def current(self, resource: Ref) -> Lease | None:
        key = self._key(resource)
        row = (
            (await self.scope.db.execute(select(leases).filter_by(**key))).mappings().one_or_none()
        )
        if row is None or row["holder"] is None:
            return None
        try:
            lease = Lease(
                resource=resource,
                holder=row["holder"],
                fence=row["fence"],
                expires_at=datetime.fromisoformat(row["expires_at"]),
            )
        except (ValueError, TypeError, EAIEFError) as error:
            raise StorageIntegrity("The stored lease failed verification.") from error
        return lease if lease.expires_at > self.scope.clock.now() else None

    async def acquire(self, resource: Ref, holder: str, ttl_seconds: int) -> Lease:
        with self.scope.operation(write=True):
            key = self._key(resource)
            if type(ttl_seconds) is not int or ttl_seconds <= 0 or not holder.strip():
                raise InvalidValue("A lease requires a holder and a positive duration.")
            if await self.current(resource) is not None:
                raise StorageConflict("The resource is leased.")
            previous = await self.scope.db.scalar(select(leases.c.fence).filter_by(**key))
            try:
                expiry = as_utc(self.scope.clock.now()) + timedelta(seconds=ttl_seconds)
            except OverflowError as error:
                raise InvalidValue("The requested lease duration is too long.") from error
            lease = Lease(
                resource=resource, holder=holder, fence=(previous or 0) + 1, expires_at=expiry
            )
            values = dict(
                holder=holder,
                fence=lease.fence,
                expires_at=expiry.isoformat(timespec="microseconds"),
            )
            statement = (
                insert(leases).values(**key)
                if previous is None
                else update(leases).filter_by(**key)
            )
            await self.scope.db.execute(statement.values(**values))
            return lease

    async def require(self, lease: Lease) -> None:
        if await self.current(lease.resource) != lease:
            raise StorageConflict("The lease is expired or its fence is stale.")

    async def renew(self, lease: Lease, seconds: int) -> Lease:
        """Extend a currently owned generation without minting another fence."""
        if type(seconds) is not int or seconds < 1:
            raise InvalidValue("A lease requires a positive duration.")
        with self.scope.operation(write=True):
            await self.require(lease)
            now = as_utc(self.scope.clock.now())
            if now >= lease.expires_at:
                raise StorageConflict("Cannot renew an expired lease.")
            try:
                expires = now + timedelta(seconds=seconds)
            except OverflowError as error:
                raise InvalidValue("The requested lease duration is too long.") from error
            await self.scope.db.execute(
                update(leases)
                .filter_by(**self._key(lease.resource))
                .values(expires_at=expires.isoformat(timespec="microseconds"))
            )
            return Lease(
                resource=lease.resource, holder=lease.holder, fence=lease.fence, expires_at=expires
            )

    async def release(self, lease: Lease) -> None:
        with self.scope.operation(write=True):
            await self.require(lease)
            await self.scope.db.execute(
                update(leases).filter_by(**self._key(lease.resource)).values(holder=None)
            )
