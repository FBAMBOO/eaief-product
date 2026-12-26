"""Propose and explicitly validate immutable task plans under the tenant writer."""

from dataclasses import asdict

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict
from eaief.kernel.ids import parse_id
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, Plan, PolicyDecision, ProposePlan, Task, ValidatePlan
from eaief.ports import SecurityUnit, transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.services.capabilities.registry import CapabilityRegistry, registered
from eaief.services.capabilities.requests import (
    Check,
    governed_write,
    permission,
    plan_notice,
    require_current,
    verdict,
)

from .validation import required_capabilities


def profile_checks(document: JsonObject) -> bool:
    """Graph and present access are unconditional. A profile may also require step criteria."""
    values = document.unpack()
    checks = values.get("checks")
    if (
        set(values) != {"checks"}
        or not isinstance(checks, list)
        or any(check != "step_criteria" for check in checks)
        or len(checks) > 1
    ):
        raise InvalidValue("A validation profile contains an unknown or repeated check.")
    return bool(checks)


async def profile_document(unit: SecurityUnit, profile: Ref, tenant: str) -> JsonObject:
    """Read an exact tenant-visible profile revision or raise MissingRecord."""
    if profile.kind != "other_registered" or profile.tenant != tenant:
        raise MissingRecord("The validation profile is unavailable.")
    stored = await (await action_data(unit)).get("profile", profile.id, profile.revision)
    if stored is None or stored.target != profile:
        raise MissingRecord("The validation profile is unavailable.")
    return stored.document


async def current_plan(unit: SecurityUnit, target: Ref) -> Plan:
    """Load a plan only when its revision owns the logical task head."""
    plan = await (await unit.repository(Plan)).get(target)
    head = await (await action_data(unit)).latest("plan", plan.task.id)
    if head is None or head.target != target:
        raise StorageConflict("The plan revision is not the current head.")
    return plan


class Planning:
    """Store, supersede and validate task plans against immutable declarative profiles."""

    def __init__(self, registry: CapabilityRegistry) -> None:
        self.registry = registry
        self.policy = registry.policy

    async def install_profile(self, ctx: RequestContext, profile: Ref, document: JsonObject) -> Ref:
        """Install the next profile revision. Reject unknown checks, revisions and request conflicts."""

        async def check(unit: SecurityUnit) -> None:
            if profile.kind != "other_registered":
                raise InvalidValue("Expected a plan validation profile.")
            parse_id(profile.id, expected_prefix="vpf")
            profile_checks(document)

        async def write(unit: SecurityUnit, decision: PolicyDecision) -> Ref:
            data = await action_data(unit)
            previous = await data.latest("profile", profile.id)
            if profile.revision != (previous.sequence + 1 if previous else 1):
                raise StorageConflict(
                    "The validation profile revision has a different predecessor."
                )
            await data.append(
                "profile", profile.id, ActionLink(profile.revision, profile, document)
            )
            return profile

        return await governed_write(
            self.policy,
            ctx,
            "plan.profile.install",
            profile,
            ctx.request_id,
            document,
            check,
            write,
        )

    async def _plan_permissions(
        self, ctx: RequestContext, plan: Plan
    ) -> list[PolicyDecision | None]:
        permits = [await permission(self.policy, ctx, "task.read", plan.task)]
        for cap in dict.fromkeys(step.capability for step in plan.steps):
            permits.extend(await self.registry.permissions(ctx, cap))
        return permits

    async def _check_graph(self, unit: SecurityUnit, plan: Plan) -> None:
        await (await unit.repository(Task)).get(plan.task)
        for cap in required_capabilities(plan):
            await registered(unit, cap)

    async def propose(
        self, ctx: RequestContext, command: ProposePlan, *, guard: Check | None = None
    ) -> Ref:
        """Check the graph and permissions, then append one successor or raise StorageConflict.

        ``guard`` runs inside the transaction that stores the plan, after the other checks, so a
        condition it reads cannot change between the check and the write (245.4.4).
        """
        plan = command.plan
        target = Ref("plan", plan.id, plan.revision, plan.tenant)
        permits = await self._plan_permissions(ctx, plan)
        permits.append(await permission(self.policy, ctx, "plan.read", target))

        async def check(unit: SecurityUnit) -> None:
            if command.tenant != ctx.tenant or plan.tenant != ctx.tenant:
                raise InvalidValue("The plan and command must belong to this tenant.")
            await require_current(unit, ctx, permits)
            await self._check_graph(unit, plan)
            if guard is not None:
                await guard(unit)

        async def write(unit: SecurityUnit, decision: PolicyDecision) -> Ref:
            data = await action_data(unit)
            head = await data.latest("plan", plan.task.id)
            if (
                plan.previous != (head.target if head else None)
                or plan.revision != (head.sequence + 1 if head else 1)
                or (head is not None and plan.id != head.target.id)
            ):
                raise StorageConflict("Another revision owns the plan head.")
            repo = await unit.repository(Plan)
            try:
                await repo.get(target)
            except MissingRecord:
                pass
            else:
                raise StorageConflict("The plan revision already belongs to a lineage.")
            fields = plan.model_dump(mode="json")
            fields.update(created_by=ctx.principal, created_at=self.policy.clock.now().isoformat())
            await repo.append(Plan.model_validate_json(canonical_json(fields)), plan.revision - 1)
            await data.append(
                "plan", plan.task.id, ActionLink(plan.revision, target, JsonObject({}))
            )
            await plan_notice(self.policy, unit, ctx, "eaief.plan.proposed.v1", target, decision)
            return target

        return await governed_write(
            self.policy,
            ctx,
            "plan.propose",
            plan.task,
            command.idempotency_key,
            JsonObject(command.model_dump(mode="json")),
            check,
            write,
        )

    async def validate(self, ctx: RequestContext, command: ValidatePlan) -> Ref:
        """Record the exact head and profile outcome. Only a successful check emits plan.validated."""
        target, profile = command.plan, command.profile
        read = await permission(self.policy, ctx, "plan.read", target)
        permits = [read, await permission(self.policy, ctx, "plan.profile.read", profile)]
        async with transaction(self.policy.store, ctx, write=False) as reader:
            try:
                await require_current(reader, ctx, (read,))
                plan = await (await reader.repository(Plan)).get(target)
            except MissingRecord:
                plan = None
        if plan is not None:
            permits.extend(await self._plan_permissions(ctx, plan))

        async def check(unit: SecurityUnit) -> None:
            if command.tenant != ctx.tenant:
                raise InvalidValue("The validation command must belong to this tenant.")
            await require_current(unit, ctx, permits)
            if plan is None:
                raise MissingRecord("The plan revision is unavailable.")
            row = await current_plan(unit, target)
            await self._check_graph(unit, row)
            criteria = profile_checks(await profile_document(unit, profile, ctx.tenant))
            if criteria and any(not step.criteria for step in row.steps):
                raise InvalidValue("The validation profile requires criteria on each step.")

        async def record(unit: SecurityUnit, result: Ref) -> None:
            data = await action_data(unit)
            key = digest(asdict(target))
            prior = await data.latest("plan-validation", key)
            document = JsonObject(
                {"profile": asdict(profile)} if profile.tenant == ctx.tenant else {}
            )
            await data.append(
                "plan-validation",
                key,
                ActionLink(prior.sequence + 1 if prior else 1, result, document),
            )

        async def write(unit: SecurityUnit, decision: PolicyDecision) -> Ref:
            result = await verdict(self.policy, unit, ctx, target)
            await record(unit, result)
            await plan_notice(
                self.policy, unit, ctx, "eaief.plan.validated.v1", target, decision, result, profile
            )
            return result

        return await governed_write(
            self.policy,
            ctx,
            "plan.validate",
            target,
            command.idempotency_key,
            JsonObject(command.model_dump(mode="json")),
            check,
            write,
            failed=record,
        )
