"""Direct-store recovery for a previously provisioned tenant."""

import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import cast

from eaief.kernel.canonical import digest
from eaief.kernel.clock import Clock, SystemClock
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict
from eaief.kernel.ids import parse_id
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PolicyRequest, Principal
from eaief.model.policy import policy_decision
from eaief.ports import PolicyEngine, SecurityStore, SecurityUnit, transaction
from eaief.services.policy import Enforcement, default_bundle
from eaief.services.policy.bundles import DEFAULT_ADMIN_ROLE
from eaief.services.policy.enforcement import operation_deadline

from .identity import IssuedKey, issue_credential

StoreOpener = Callable[[str, Clock], AbstractAsyncContextManager[SecurityStore]]


class OfflineRecovery:
    """Operator capability that requires a store. No API credential or authenticated context is accepted."""

    def __init__(self, enforcement: Enforcement) -> None:
        self.enforcement = enforcement

    async def _principal(
        self, unit: SecurityUnit, ctx: RequestContext, name: str, role: str
    ) -> Ref:
        state = await unit.security()
        repo = await unit.repository(Principal)
        current = await state.get("principal", ctx.principal)
        version = 0
        attrs = JsonObject({})
        roles: tuple[str, ...] = ()
        if current is not None:
            revision = current.unpack().get("revision")
            if type(revision) is not int:
                raise InvalidValue("Invalid stored principal revision.")
            version = revision
            previous = await repo.get(Ref("other_registered", ctx.principal, version, ctx.tenant))
            attrs, roles = previous.attributes, previous.roles
            same = previous.name == name and role in roles
        else:
            same = False
        if not same:
            record = Principal(
                id=ctx.principal,
                tenant=ctx.tenant,
                created_by=ctx.principal,
                created_at=self.enforcement.clock.now(),
                revision=version + 1,
                name=name,
                attributes=attrs,
                roles=tuple(sorted({*roles, role})),
            )
            await repo.append(record, version)
            version = record.revision
        await state.put(
            "principal", ctx.principal, JsonObject({"enabled": True, "revision": version})
        )
        return Ref("other_registered", ctx.principal, version, ctx.tenant)

    async def recover(
        self,
        tenant: str,
        principal: str,
        name: str,
        request_id: str,
        *,
        revision: str | None = None,
        role: str | None = None,
    ) -> IssuedKey:
        """Restore a named operator and policy atomically. The same request discloses its key once."""
        parse_id(tenant, expected_prefix="ten")
        parse_id(principal, expected_prefix="pri")
        if not name.strip() or (role is not None and not role.strip()):
            raise InvalidValue("Recovery needs a principal name and a nonempty role.")
        ctx = RequestContext(
            tenant,
            principal,
            frozenset(),
            {},
            "Offline administrative recovery",
            request_id,
            request_id,
            ControlMode.EAIEF_CONTROLLED,
        )
        target = Ref("other_registered", tenant, 1, tenant)
        fingerprint = digest(
            {"principal": principal, "name": name, "revision": revision, "role": role}
        )
        with operation_deadline(self.enforcement.timeout) as deadline:
            async with transaction(self.enforcement.store, ctx) as unit:
                state = await unit.security()
                tenant_row = await state.get("tenant", "self")
                if tenant_row is None or not tenant_row.unpack().get("founder"):
                    raise MissingRecord("Tenant has not been bootstrapped.")
                old = await state.get("offline-recovery", request_id)
                if old is not None:
                    data = old.unpack()
                    if data.get("fingerprint") != fingerprint:
                        raise StorageConflict(
                            "The recovery request identifies a different operation."
                        )
                    return IssuedKey(str(data["key"]), None)
                values = tenant_row.unpack()
                assigned = (
                    role if role is not None else values.get("bootstrap_role", DEFAULT_ADMIN_ROLE)
                )
                if not isinstance(assigned, str) or not assigned.strip():
                    raise InvalidValue("Invalid stored bootstrap role.")
                if revision is None:
                    address = await state.save_bundle(default_bundle(assigned))
                else:
                    await state.bundle(revision)
                    address = revision
                await state.put("tenant", "self", JsonObject(values | {"enabled": True}))
                await state.put("role", assigned, JsonObject({"enabled": True}))
                operator = await self._principal(unit, ctx, name, assigned)
                await state.put("policy", "active", JsonObject({"epoch": address}))
                arguments = JsonObject({"epoch": address})
                for action in ("admin.policy.install", "admin.policy.activate"):
                    checked = await self.enforcement.evaluate_staged(
                        unit,
                        ctx,
                        PolicyRequest(action=action, resource=target, attributes=arguments),
                        deadline.deadline,
                    )
                    if checked.decision.effect != "permit":
                        raise StorageConflict(
                            "The chosen recovery policy does not restore policy administration."
                        )
                key = await issue_credential(unit, operator, None, self.enforcement.ids)
                await state.put(
                    "offline-recovery",
                    request_id,
                    JsonObject({"fingerprint": fingerprint, "key": key.identifier}),
                )
                decision = policy_decision(
                    self.enforcement.clock,
                    self.enforcement.ids,
                    ctx,
                    PolicyRequest(action="admin.recover", resource=target, attributes=arguments),
                    address,
                    "permit",
                )
                await self.enforcement.record(
                    unit,
                    ctx,
                    decision,
                    None,
                    (
                        "Offline operator recovery.",
                        f"Enabled principal {principal}.",
                        f"Issued key identifier {key.identifier}.",
                    ),
                )
                return key


async def recover_database(
    opener: StoreOpener,
    database: str,
    tenant: str,
    principal: str,
    name: str,
    request_id: str,
    revision: str | None,
    role: str | None,
) -> str:
    """Compose the offline operator against installed storage and the portable interpreter."""
    clock = SystemClock()
    factory = discover_plugins("eaief.policy")["builtin"].factory
    async with opener(database, clock) as store:
        service = Enforcement(store, clock, lambda: cast(PolicyEngine, factory({})))
        key = await OfflineRecovery(service).recover(
            tenant, principal, name, request_id, revision=revision, role=role
        )
    response = {"identifier": key.identifier}
    try:
        secret = key.take()
    except InvalidValue:
        pass
    else:
        response["key"] = secret.get_secret_value()
    return json.dumps(response)
