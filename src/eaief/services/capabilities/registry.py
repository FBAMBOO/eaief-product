"""Resolve only immutable revisions admitted by RegisterCapability."""

from collections.abc import Mapping
from dataclasses import replace

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidPlugin, InvalidValue, MissingRecord, StorageConflict
from eaief.kernel.plugins import Plugin, discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import AdapterManifest, Capability, JsonObject, PolicyDecision, RegisterCapability
from eaief.ports import SecurityUnit, transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.ports.tool_dispatch import BindableTool, ToolGrant, ToolUnsupported
from eaief.services.policy import Enforcement

from .requests import governed_write, permission, require_current
from .validation import validate_registration


async def registered(unit: SecurityUnit, target: Ref) -> Capability:
    """Load the exact admitted revision or raise MissingRecord for an unregistered descriptor."""
    cap = await (await unit.repository(Capability)).get(target)
    link = await (await action_data(unit)).get("capability", target.id, target.revision)
    if link is None or cap.adapter is None or link.target != cap.adapter:
        raise MissingRecord("The capability revision is unavailable.")
    return cap


class CapabilityRegistry:
    """Admit descriptors for installed Tool manifests and resolve them under current policy."""

    def __init__(
        self,
        policy: Enforcement,
        installed: Mapping[str, Plugin] | None = None,
        *,
        configured: Mapping[Ref, object] | None = None,
    ) -> None:
        self.policy = policy
        self.configured = dict(configured or {})
        self.installed = dict(discover_plugins("eaief.tools") if installed is None else installed)

    def tool(self, adapter: Ref) -> BindableTool:
        """Resolve a trusted, configured installation by its exact tenant-local revision."""
        instance = self.configured.get(adapter)
        if not isinstance(instance, BindableTool) or not callable(instance.bind):
            raise ToolUnsupported()
        try:
            # This grant has no issuing gate. A local binding probe cannot dispatch.
            probe = instance.bind(ToolGrant())
            if probe is not instance and all(
                callable(getattr(probe, method, None))
                for method in ("describe", "submit", "cancel", "compensate", "readback", "status")
            ):
                return instance
        except Exception:
            pass
        raise ToolUnsupported()

    async def register(self, ctx: RequestContext, command: RegisterCapability) -> Ref:
        """Register one immutable revision or raise a typed schema, adapter, access or predecessor refusal."""
        capability = command.capability
        target = Ref("capability", capability.id, capability.revision, capability.tenant)
        access = await permission(self.policy, ctx, "adapter.read", command.adapter)

        async def check(unit: SecurityUnit) -> None:
            await require_current(unit, ctx, (access,))
            manifest = await (await unit.repository(AdapterManifest)).get(command.adapter)
            validate_registration(command, manifest, self.installed)
            try:
                self.tool(command.adapter)
            except ToolUnsupported:
                raise InvalidPlugin(
                    "The installed Tool does not support governed binding."
                ) from None
            if capability.adapter is not None and capability.adapter != command.adapter:
                raise InvalidValue("The descriptor and command name different adapter revisions.")

        async def write(unit: SecurityUnit, decision: PolicyDecision) -> Ref:
            data = await action_data(unit)
            previous = await data.latest("capability", target.id)
            if previous is not None and target.revision != previous.sequence + 1:
                raise StorageConflict("The capability revision has a different predecessor.")
            repo = await unit.repository(Capability)
            try:
                await repo.get(target)
            except MissingRecord:
                pass
            else:
                raise StorageConflict("The capability revision already exists.")
            if target.revision > 1:
                await repo.get(replace(target, revision=target.revision - 1))
            fields = capability.model_dump(mode="json", exclude={"digest"})
            fields.update(
                adapter=command.model_dump(mode="json")["adapter"],
                created_by=ctx.principal,
                created_at=self.policy.clock.now().isoformat(),
            )
            row = Capability.model_validate_json(canonical_json(fields))
            await repo.append(row, row.revision - 1)
            await data.append(
                "capability",
                target.id,
                ActionLink(target.revision, command.adapter, JsonObject({})),
            )
            return target

        return await governed_write(
            self.policy,
            ctx,
            "capability.register",
            target,
            command.idempotency_key,
            JsonObject(command.model_dump(mode="json")),
            check,
            write,
        )

    async def permissions(self, ctx: RequestContext, target: Ref) -> list[PolicyDecision | None]:
        """Check the capability revision and each permission named by its registered descriptor."""
        use = await permission(self.policy, ctx, "capability.use", target)
        if use is None:
            return [None]
        async with transaction(self.policy.store, ctx, write=False) as reader:
            try:
                await require_current(reader, ctx, (use,))
                cap = await registered(reader, target)
            except MissingRecord:
                return [None]
        permits: list[PolicyDecision | None] = [use]
        for action in dict.fromkeys(cap.permissions):
            permits.append(await permission(self.policy, ctx, action, target))
        return permits

    async def resolve(self, ctx: RequestContext, target: Ref) -> Capability:
        """Return the authoritative descriptor only while the caller holds every required permission."""
        permits = await self.permissions(ctx, target)
        async with transaction(self.policy.store, ctx, write=False) as reader:
            await require_current(reader, ctx, permits)
            return await registered(reader, target)
