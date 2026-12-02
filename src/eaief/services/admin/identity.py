"""Tenant administration and explicit, audited bootstrap."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Protocol

import anyio
from pydantic import SecretStr

from eaief.kernel.clock import as_utc
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import AuthenticationFailed, InvalidValue, MissingRecord, StorageConflict
from eaief.kernel.ids import IdGenerator, parse_id
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PolicyRequest, Principal, Tenant
from eaief.model.policy import policy_decision
from eaief.ports import SecurityUnit, transaction
from eaief.services.policy import Enforcement, default_bundle
from eaief.services.policy.bundles import DEFAULT_ADMIN_ROLE
from eaief.services.policy.enforcement import identity, operation_deadline


class Authenticator(Protocol):
    """Pluggable credential verification; request metadata confers no identity or roles."""

    async def authenticate(
        self,
        tenant: str,
        credential: SecretStr,
        *,
        purpose: str,
        request_id: str,
        trace_id: str,
        control_mode: ControlMode,
    ) -> RequestContext: ...


@dataclass(repr=False)
class IssuedKey:
    """One-shot disclosure. Idempotent replays return only the public identifier."""

    identifier: str
    _value: SecretStr | None = field(repr=False)

    def take(self) -> SecretStr:
        """Return secret material once. Rotate a lost or previously disclosed key."""
        if self._value is None:
            raise InvalidValue("Key material has already been disclosed.")
        result, self._value = self._value, None
        return result


@dataclass(frozen=True)
class Bootstrap:
    """Persistent identities plus the first administrator's one-time credential."""

    tenant: Ref
    principal: Ref
    key: IssuedKey


async def issue_credential(
    unit: SecurityUnit, principal: Ref, expires: datetime | None, ids: IdGenerator
) -> IssuedKey:
    """Stage the verifier and retain the one-time plaintext only in the returned object."""
    state = await unit.security()
    binding = await state.get("principal", principal.id)
    if binding is None or binding.unpack().get("enabled") is not True:
        raise MissingRecord("Principal unavailable.")
    identifier = ids.new("key")
    raw = identifier + "." + secrets.token_urlsafe(32)
    await state.put(
        "key",
        identifier,
        JsonObject(
            {
                "principal": principal.id,
                "digest": hashlib.sha256(raw.encode()).hexdigest(),
                "expires": None if expires is None else as_utc(expires).isoformat(),
                "enabled": True,
            }
        ),
    )
    return IssuedKey(identifier, SecretStr(raw))


class Identity:
    """Create and administer tenant-scoped principals, roles and high-entropy API keys."""

    def __init__(self, enforcement: Enforcement) -> None:
        self.enforcement = enforcement

    async def _issue(
        self, unit: SecurityUnit, principal: Ref, expires: datetime | None
    ) -> IssuedKey:
        return await issue_credential(unit, principal, expires, self.enforcement.ids)

    async def bootstrap(
        self,
        ctx: RequestContext,
        tenant_name: str,
        principal_name: str,
        *,
        role: str = DEFAULT_ADMIN_ROLE,
    ) -> Bootstrap:
        """Provision a new tenant offline. A replay must identify the same initial administrator."""
        parse_id(ctx.tenant, expected_prefix="ten")
        parse_id(ctx.principal, expected_prefix="pri")
        tenant_ref = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
        principal_ref = Ref("other_registered", ctx.principal, 1, ctx.tenant)
        document = default_bundle(role)
        with operation_deadline(self.enforcement.timeout):
            async with transaction(self.enforcement.store, ctx) as unit:
                state = await unit.security()
                existing = await state.get("tenant", "self")
                if existing is not None:
                    data = existing.unpack()
                    if (
                        data.get("founder"),
                        data.get("tenant_name"),
                        data.get("principal_name"),
                        data.get("bootstrap_role", DEFAULT_ADMIN_ROLE),
                    ) != (ctx.principal, tenant_name, principal_name, role):
                        raise StorageConflict("Tenant already provisioned.")
                    return Bootstrap(
                        tenant_ref, principal_ref, IssuedKey(str(data["initial_key"]), None)
                    )
                now = self.enforcement.clock.now()
                tenant = Tenant(
                    id=ctx.tenant,
                    tenant=ctx.tenant,
                    created_by=ctx.principal,
                    created_at=now,
                    revision=1,
                    name=tenant_name,
                )
                principal = Principal(
                    id=ctx.principal,
                    tenant=ctx.tenant,
                    created_by=ctx.principal,
                    created_at=now,
                    revision=1,
                    name=principal_name,
                    roles=(role,),
                    attributes=JsonObject({}),
                )
                await (await unit.repository(Tenant)).append(tenant, 0)
                await (await unit.repository(Principal)).append(principal, 0)
                await state.put(
                    "principal", ctx.principal, JsonObject({"enabled": True, "revision": 1})
                )
                await state.put("role", role, JsonObject({"enabled": True}))
                key = await self._issue(unit, principal_ref, None)
                await state.put(
                    "tenant",
                    "self",
                    JsonObject(
                        {
                            "enabled": True,
                            "founder": ctx.principal,
                            "initial_key": key.identifier,
                            "tenant_name": tenant_name,
                            "principal_name": principal_name,
                            "bootstrap_role": role,
                        }
                    ),
                )
                address = await state.save_bundle(document)
                await state.put("policy", "active", JsonObject({"epoch": address}))
                decision = policy_decision(
                    self.enforcement.clock,
                    self.enforcement.ids,
                    ctx,
                    PolicyRequest(
                        action="admin.bootstrap", resource=tenant_ref, attributes=JsonObject({})
                    ),
                    address,
                    "permit",
                )
                await self.enforcement.record(
                    unit, ctx, decision, None, ("Explicit initial provisioning.",)
                )
                return Bootstrap(tenant_ref, principal_ref, key)

    async def authenticate(
        self,
        tenant: str,
        credential: SecretStr,
        *,
        purpose: str,
        request_id: str,
        trace_id: str,
        control_mode: ControlMode,
    ) -> RequestContext:
        """Verify possession and live status. Every bad credential or unavailable binding fails uniformly."""
        try:
            raw = credential.get_secret_value()
            prefix, _, _ = raw.partition(".")
            fingerprint = hashlib.sha256(raw.encode()).hexdigest()
            lookup = RequestContext(
                tenant,
                "authentication",
                frozenset(),
                {},
                purpose,
                request_id,
                trace_id,
                control_mode,
            )
            with anyio.fail_after(self.enforcement.timeout):
                async with transaction(self.enforcement.store, lookup, write=False) as unit:
                    key = await (await unit.security()).get("key", prefix)
                    data = key.unpack() if key else {}
                    expected = data.get("digest", "0" * 64)
                    if (
                        not isinstance(expected, str)
                        or not hmac.compare_digest(expected, fingerprint)
                        or data.get("enabled") is not True
                    ):
                        raise ValueError
                    expiry = data["expires"]
                    if expiry is not None:
                        if not isinstance(expiry, str) or (
                            self.enforcement.clock.now() >= datetime.fromisoformat(expiry)
                        ):
                            raise ValueError
                    actor = data.get("principal")
                    if not isinstance(actor, str):
                        raise ValueError
                    caller = await identity(unit, replace(lookup, principal=actor))
                    if caller is not None:
                        return caller
        except Exception:
            pass
        raise AuthenticationFailed("The credential could not be authenticated.") from None

    async def create_principal(
        self,
        ctx: RequestContext,
        target: Ref,
        name: str,
        roles: tuple[str, ...] = (),
        attributes: JsonObject | None = None,
        *,
        acknowledge_lockout: bool = False,
    ) -> Ref:
        """Create one principal with existing enabled roles at a caller-assigned identifier."""
        parse_id(target.id, expected_prefix="pri")
        attrs = attributes or JsonObject({})

        async def create(unit: SecurityUnit) -> JsonObject:
            state = await unit.security()
            if await state.get("principal", target.id) is not None:
                raise StorageConflict("Principal already exists.")
            for role in roles:
                await self._enabled_role(unit, role)
            record = Principal(
                id=target.id,
                tenant=ctx.tenant,
                revision=1,
                created_at=self.enforcement.clock.now(),
                created_by=ctx.principal,
                name=name,
                roles=roles,
                attributes=attrs,
            )
            await (await unit.repository(Principal)).append(record, 0)
            await state.put("principal", target.id, JsonObject({"enabled": True, "revision": 1}))
            return JsonObject({"principal": target.id})

        await self.enforcement.change(
            ctx,
            "admin.principal.create",
            target,
            JsonObject({"name": name, "roles": list(roles), "attributes": attrs.unpack()}),
            create,
            acknowledge_lockout=acknowledge_lockout,
        )
        return Ref("other_registered", target.id, 1, ctx.tenant)

    async def _enabled_role(self, unit: SecurityUnit, name: str) -> None:
        role = await (await unit.security()).get("role", name)
        if role is None or role.unpack().get("enabled") is not True:
            raise MissingRecord("Role unavailable.")

    async def set_role(
        self,
        ctx: RequestContext,
        tenant: Ref,
        name: str,
        enabled: bool,
        *,
        acknowledge_lockout: bool = False,
    ) -> None:
        """Create, enable or disable a named role. Disabled roles confer no authority."""
        if not name.strip():
            raise InvalidValue("A role needs a name.")

        async def update(unit: SecurityUnit) -> JsonObject:
            await (await unit.security()).put("role", name, JsonObject({"enabled": enabled}))
            return JsonObject({"role": name, "enabled": enabled})

        await self.enforcement.change(
            ctx,
            "admin.role.set",
            tenant,
            JsonObject({"role": name, "enabled": enabled}),
            update,
            acknowledge_lockout=acknowledge_lockout,
        )

    async def assign_roles(
        self,
        ctx: RequestContext,
        target: Ref,
        roles: tuple[str, ...],
        *,
        acknowledge_lockout: bool = False,
    ) -> None:
        """Replace a principal's assignments through an immutable principal revision."""

        async def update(unit: SecurityUnit) -> JsonObject:
            for role in roles:
                await self._enabled_role(unit, role)
            state = await unit.security()
            row = await state.get("principal", target.id)
            if row is None:
                raise MissingRecord("Principal unavailable.")
            old = row.unpack()
            repo = await unit.repository(Principal)
            previous = await repo.get(target)
            if old.get("revision") != target.revision:
                raise StorageConflict("Principal revision changed.")
            value = Principal(
                id=target.id,
                tenant=ctx.tenant,
                revision=target.revision + 1,
                created_by=ctx.principal,
                created_at=self.enforcement.clock.now(),
                name=previous.name,
                attributes=previous.attributes,
                roles=roles,
            )
            await repo.append(value, target.revision)
            await state.put("principal", target.id, JsonObject(old | {"revision": value.revision}))
            return JsonObject({"principal": target.id, "revision": value.revision})

        await self.enforcement.change(
            ctx,
            "admin.roles.assign",
            target,
            JsonObject({"roles": list(roles), "revision": target.revision}),
            update,
            acknowledge_lockout=acknowledge_lockout,
        )

    async def set_enabled(
        self, ctx: RequestContext, target: Ref, enabled: bool, *, acknowledge_lockout: bool = False
    ) -> None:
        """Enable or disable the identified tenant, principal or key. Revoked keys stay revoked."""
        namespace = {"ten": "tenant", "pri": "principal", "key": "key"}.get(
            target.id.partition("_")[0]
        )
        if namespace is None:
            raise InvalidValue("Unsupported identity resource.")
        key = "self" if namespace == "tenant" else target.id

        async def update(unit: SecurityUnit) -> JsonObject:
            state = await unit.security()
            old = await state.get(namespace, key)
            if old is None or (namespace == "tenant" and target.id != ctx.tenant):
                raise MissingRecord("Identity unavailable.")
            values = old.unpack()
            if values.get("revoked") is True and enabled:
                raise StorageConflict("A revoked key cannot be enabled.")
            await state.put(namespace, key, JsonObject(values | {"enabled": enabled}))
            return JsonObject({"identifier": target.id, "enabled": enabled})

        await self.enforcement.change(
            ctx,
            f"admin.{namespace}.status",
            target,
            JsonObject({"enabled": enabled}),
            update,
            acknowledge_lockout=acknowledge_lockout,
        )

    async def issue_key(
        self,
        ctx: RequestContext,
        principal: Ref,
        *,
        expires: datetime | None = None,
        acknowledge_lockout: bool = False,
    ) -> IssuedKey:
        """Issue a random one-time key for an enabled principal."""
        issued = None

        async def create(unit: SecurityUnit) -> JsonObject:
            nonlocal issued
            issued = await self._issue(unit, principal, expires)
            return JsonObject({"identifier": issued.identifier})

        result = await self.enforcement.change(
            ctx,
            "admin.key.issue",
            principal,
            JsonObject({"expires": as_utc(expires).isoformat() if expires else None}),
            create,
            acknowledge_lockout=acknowledge_lockout,
        )
        return issued or IssuedKey(str(result.unpack()["identifier"]), None)

    async def revoke_key(
        self, ctx: RequestContext, target: Ref, *, acknowledge_lockout: bool = False
    ) -> None:
        """Permanently revoke the public key identifier."""

        async def revoke(unit: SecurityUnit) -> JsonObject:
            await self._revoke(unit, target)
            return JsonObject({"revoked": target.id})

        await self.enforcement.change(
            ctx,
            "admin.key.revoke",
            target,
            JsonObject({}),
            revoke,
            acknowledge_lockout=acknowledge_lockout,
        )

    async def _revoke(self, unit: SecurityUnit, target: Ref) -> str:
        state = await unit.security()
        row = await state.get("key", target.id)
        if row is None:
            raise MissingRecord("Key unavailable.")
        data = row.unpack()
        if data.get("revoked") is True:
            raise StorageConflict("Key already revoked.")
        await state.put("key", target.id, JsonObject(data | {"enabled": False, "revoked": True}))
        return str(data["principal"])

    async def rotate_key(
        self,
        ctx: RequestContext,
        target: Ref,
        *,
        expires: datetime | None = None,
        acknowledge_lockout: bool = False,
    ) -> IssuedKey:
        """Revoke the old key and issue its replacement in the same writer transaction."""
        issued = None

        async def rotate(unit: SecurityUnit) -> JsonObject:
            nonlocal issued
            actor = await self._revoke(unit, target)
            issued = await self._issue(unit, Ref("other_registered", actor, 1, ctx.tenant), expires)
            return JsonObject({"identifier": issued.identifier})

        result = await self.enforcement.change(
            ctx,
            "admin.key.rotate",
            target,
            JsonObject({"expires": as_utc(expires).isoformat() if expires else None}),
            rotate,
            acknowledge_lockout=acknowledge_lockout,
        )
        return issued or IssuedKey(str(result.unpack()["identifier"]), None)
