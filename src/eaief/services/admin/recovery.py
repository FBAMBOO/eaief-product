"""Direct-store recovery for a previously provisioned tenant."""

import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import cast

from pydantic import TypeAdapter, ValidationError

from eaief.kernel.canonical import digest
from eaief.kernel.clock import Clock, SystemClock
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.ids import parse_id
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PolicyRequest, Principal
from eaief.model.base import Digest
from eaief.model.policy import policy_decision
from eaief.ports import PolicyEngine, SecurityStore, SecurityUnit, transaction
from eaief.services.policy import Enforcement, default_bundle
from eaief.services.policy.bundles import DEFAULT_ADMIN_ROLE
from eaief.services.policy.enforcement import active_address

from .identity import issue_credential
from .keys import IssuedKey, KeyRegistration, registration_arguments

StoreOpener = Callable[[str, Clock], AbstractAsyncContextManager[SecurityStore]]
_public_address = TypeAdapter(Digest | None)
_choose_policy = (
    "The active policy cannot restore administration. Supply a stored content address with "
    "--policy-revision or select the packaged policy with --packaged-policy."
)


@dataclass(frozen=True)
class RecoveredKey(IssuedKey):
    """The first successful recovery includes the public policy transition."""

    revision_before: str | None
    revision_after: str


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
        registration: KeyRegistration | None = None,
        revision: str | None = None,
        packaged_policy: bool = False,
        role: str | None = None,
    ) -> IssuedKey:
        """Restore a named operator and policy atomically. Register the operator's caller-held key."""
        parse_id(tenant, expected_prefix="ten")
        parse_id(principal, expected_prefix="pri")
        if not name.strip() or (role is not None and not role.strip()):
            raise InvalidValue("Recovery needs a principal name and a nonempty role.")
        if type(packaged_policy) is not bool or (packaged_policy and revision is not None):
            raise InvalidValue("Choose at most one of --policy-revision and --packaged-policy.")
        try:
            _public_address.validate_python(revision, strict=True)
        except ValidationError:
            raise InvalidValue("Supply a valid stored policy content address.") from None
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
            {
                "principal": principal,
                "name": name,
                # Keep existing request receipts replayable. A tagged choice distinguishes
                # the packaged policy even from its identical explicit content address.
                "revision": revision,
                "role": role,
                **registration_arguments(registration),
                **({"packaged": True} if packaged_policy else {}),
            }
        )
        async with self.enforcement.operation_deadline(
            "writer", request_id=ctx.request_id
        ) as phases:
            async with transaction(self.enforcement.store, ctx) as unit:
                state = await unit.security()
                phases.enter("request_lookup")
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
                    key = IssuedKey(str(data["key"]))
                    phases.start_commit()
                    return key
                phases.enter("operation")
                values = tenant_row.unpack()
                assigned = (
                    role if role is not None else values.get("bootstrap_role", DEFAULT_ADMIN_ROLE)
                )
                if not isinstance(assigned, str) or not assigned.strip():
                    raise InvalidValue("Invalid stored bootstrap role.")
                try:
                    before = _public_address.validate_python(await active_address(state))
                except (InvalidValue, ValidationError):
                    # A broken pointer has no public content address to report.
                    before = None
                if packaged_policy:
                    address = await state.save_bundle(default_bundle(assigned))
                elif revision is not None:
                    address = revision
                elif before is not None:
                    address = before
                else:
                    raise StorageConflict(_choose_policy)
                await state.put("tenant", "self", JsonObject(values | {"enabled": True}))
                await state.put("role", assigned, JsonObject({"enabled": True}))
                operator = await self._principal(unit, ctx, name, assigned)
                if address != before:
                    await state.put("policy", "active", JsonObject({"epoch": address}))
                phases.enter("staged_evaluation")
                try:
                    await self.enforcement.verify_recovery_policy(
                        unit, ctx, target, address, phases.deadline
                    )
                except (StorageConflict, MissingRecord, StorageIntegrity):
                    if revision is None and not packaged_policy:
                        raise StorageConflict(_choose_policy) from None
                    raise
                transition = JsonObject({"revision_before": before, "revision_after": address})
                phases.enter("operation")
                key = await issue_credential(unit, operator, None, registration)
                await state.put(
                    "offline-recovery",
                    request_id,
                    JsonObject({"fingerprint": fingerprint, "key": key.identifier}),
                )
                decision = policy_decision(
                    self.enforcement.clock,
                    self.enforcement.ids,
                    ctx,
                    PolicyRequest(action="admin.recover", resource=target, attributes=transition),
                    address,
                    "permit",
                )
                phases.enter("audit")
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
                    details=transition,
                )
                phases.start_commit()
                return RecoveredKey(key.identifier, before, address)


async def recover_database(
    opener: StoreOpener,
    database: str,
    tenant: str,
    principal: str,
    name: str,
    request_id: str,
    revision: str | None,
    role: str | None,
    packaged_policy: bool = False,
    registration: KeyRegistration | None = None,
) -> str:
    """Compose the offline operator against installed storage and the portable interpreter."""
    clock = SystemClock()
    factory = discover_plugins("eaief.policy")["builtin"].factory
    async with opener(database, clock) as store:
        service = Enforcement(store, clock, lambda: cast(PolicyEngine, factory({})))
        key = await OfflineRecovery(service).recover(
            tenant,
            principal,
            name,
            request_id,
            revision=revision,
            role=role,
            packaged_policy=packaged_policy,
            registration=registration,
        )
    response: dict[str, str | None] = {"identifier": key.identifier}
    if isinstance(key, RecoveredKey):
        response.update(
            revision_before=key.revision_before,
            revision_after=key.revision_after,
        )
    return json.dumps(response)
