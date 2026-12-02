"""Authorised, immutable policy storage and activation."""

from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model import JsonObject
from eaief.model.policy import epoch
from eaief.ports import SecurityUnit

from .bundles import load_bundle
from .enforcement import Enforcement


class Policies:
    """Store, activate or roll back a policy for the identified tenant resource."""

    def __init__(self, enforcement: Enforcement) -> None:
        self.enforcement = enforcement

    async def install(
        self, ctx: RequestContext, tenant: Ref, source: str, *, acknowledge_lockout: bool = False
    ) -> str:
        """Safely parse YAML and save its immutable revision after authorisation."""
        document = load_bundle(source)
        address = epoch(document)

        async def save(unit: SecurityUnit) -> JsonObject:
            await (await unit.security()).save_bundle(document)
            return JsonObject({"epoch": address})

        await self.enforcement.change(
            ctx,
            "admin.policy.install",
            tenant,
            JsonObject({"epoch": address}),
            save,
            acknowledge_lockout=acknowledge_lockout,
        )
        return address

    async def activate(
        self, ctx: RequestContext, tenant: Ref, address: str, *, acknowledge_lockout: bool = False
    ) -> str:
        """Atomically select a stored revision. Selecting an earlier address performs rollback."""

        async def select(unit: SecurityUnit) -> JsonObject:
            state = await unit.security()
            await state.bundle(address)
            value = JsonObject({"epoch": address})
            await state.put("policy", "active", value)
            return value

        await self.enforcement.change(
            ctx,
            "admin.policy.activate",
            tenant,
            JsonObject({"epoch": address}),
            select,
            acknowledge_lockout=acknowledge_lockout,
        )
        return address
