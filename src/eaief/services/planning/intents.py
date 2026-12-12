"""Admit the exact action on a validated plan without invoking an adapter."""

from dataclasses import asdict

from pydantic import TypeAdapter, ValidationError

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import (
    ActionIntent,
    Execution,
    JsonObject,
    PolicyDecision,
    RequestExecution,
    Validation,
)
from eaief.model.payloads import validate_instance
from eaief.ports import SecurityUnit, transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.services.capabilities.registry import registered
from eaief.services.capabilities.requests import governed_write, permission, require_current

from .service import Planning, current_plan, profile_document

ACTION_FIELDS = frozenset(
    {
        "tenant",
        "task",
        "plan",
        "step",
        "capability",
        "target",
        "parameters",
        "expected_effect",
        "idempotency_key",
    }
)


def action_digest(intent: ActionIntent) -> str:
    """Hash the nine canonical action fields. A historical intent without a step cannot be admitted."""
    if intent.step is None:
        raise InvalidValue("A governed action must name its plan step.")
    return digest(intent.model_dump(mode="json", include=set(ACTION_FIELDS)))


async def validation_profile(unit: SecurityUnit, plan: Ref) -> Ref:
    """Resolve the profile of the most recent successful check or refuse an unvalidated head."""
    link = await (await action_data(unit)).latest("plan-validation", digest(asdict(plan)))
    if link is None:
        raise InvalidValue("The plan head requires a successful validation.")
    validation = await (await unit.repository(Validation)).get(link.target)
    if validation.target != plan or validation.outcome != "passed":
        raise InvalidValue("The plan head requires a successful validation.")
    value = link.document.unpack().get("profile")
    if not isinstance(value, dict):
        raise StorageIntegrity("The recorded validation profile is unavailable.")
    try:
        return TypeAdapter(Ref).validate_json(canonical_json(value))
    except (ValidationError, InvalidValue):
        raise StorageIntegrity("The recorded validation profile is invalid.") from None


class ExecutionAppeared(MissingRecord):
    """The execution became visible after the reader collected related permissions."""


class IntentAdmission:
    """Bind exact action content and policy inputs to the tenant action key."""

    def __init__(self, planning: Planning) -> None:
        self.planning = planning
        self.policy = planning.policy

    async def admit(self, ctx: RequestContext, command: RequestExecution) -> Ref:
        """Admit an intent or return its authorised existing execution. Conflicts are audited and refused."""
        intent = command.intent
        target = Ref("other_registered", intent.id, intent.revision, intent.tenant)
        permits = await self.planning.registry.permissions(ctx, intent.capability)
        permits.append(await permission(self.policy, ctx, "task.read", intent.task))
        permits.append(await permission(self.policy, ctx, "plan.read", intent.plan))
        profile = None
        prior_intent = prior_execution = None
        preparation: InvalidValue | MissingRecord | None = None
        async with transaction(self.policy.store, ctx, write=False) as reader:
            try:
                await require_current(reader, ctx, permits)
                capability = await registered(reader, intent.capability)
                validate_instance(capability.input_schema, intent.parameters.unpack())
                profile = await validation_profile(reader, intent.plan)
                data = await action_data(reader)
                key = await data.get("intent-key", intent.idempotency_key, 1)
                if key is not None:
                    prior_intent = key.target
                    execution = await data.get(
                        "intent-execution", prior_intent.id, prior_intent.revision
                    )
                    prior_execution = execution.target if execution else None
            except (InvalidValue, MissingRecord) as error:
                preparation = error
        if profile is not None:
            permits.append(await permission(self.policy, ctx, "plan.profile.read", profile))

        if prior_intent is not None:
            permits.append(await permission(self.policy, ctx, "intent.read", prior_intent))
        if prior_execution is not None:
            permits.append(await permission(self.policy, ctx, "execution.read", prior_execution))

        async def check(unit: SecurityUnit) -> None:
            if (
                command.tenant != ctx.tenant
                or intent.tenant != ctx.tenant
                or any(
                    ref.tenant != ctx.tenant
                    for ref in (intent.task, intent.plan, intent.capability, intent.target)
                )
            ):
                raise InvalidValue("The intent and its references must belong to this tenant.")
            await require_current(unit, ctx, permits)
            if preparation is not None:
                raise preparation
            plan = await current_plan(unit, intent.plan)
            if profile is None or await validation_profile(unit, intent.plan) != profile:
                raise InvalidValue("The validated plan profile changed.")
            await profile_document(unit, profile, ctx.tenant)
            if plan.task != intent.task or not any(
                step.key == intent.step and step.capability == intent.capability
                for step in plan.steps
            ):
                raise InvalidValue("The task, step and capability must match the plan revision.")
            if intent.data_classification is None or intent.scope is None or intent.revision != 1:
                raise InvalidValue(
                    "An intent needs a classification, a scope and its first revision."
                )
            computed = action_digest(intent)
            if intent.action_digest is not None and intent.action_digest != computed:
                raise InvalidValue("The supplied action digest differs from the computed digest.")

        async def write(unit: SecurityUnit, decision: PolicyDecision) -> Ref:
            data = await action_data(unit)
            computed = action_digest(intent)
            existing = await data.get("intent-key", intent.idempotency_key, 1)
            repo = await unit.repository(ActionIntent)
            identity = await data.get("intent-identity", intent.id, 1)
            if identity is not None and (existing is None or identity.target != existing.target):
                raise StorageConflict("The intent identity is already bound.")
            if existing is not None:
                stored = await repo.get(existing.target)
                if prior_intent != existing.target and stored.created_by != ctx.principal:
                    raise MissingRecord("The admitted intent is unavailable.")
                if (
                    stored.action_digest != computed
                    or action_digest(stored) != computed
                    or stored.data_classification != intent.data_classification
                    or stored.scope != intent.scope
                ):
                    raise StorageConflict(
                        "The action key is bound to different content or policy inputs."
                    )
                if identity is None:
                    await data.append(
                        "intent-identity", intent.id, ActionLink(1, existing.target, JsonObject({}))
                    )
                return existing.target
            try:
                await repo.get(target)
            except MissingRecord:
                pass
            else:
                raise StorageConflict("The intent identity is already bound.")
            fields = intent.model_dump(mode="json", exclude={"digest"})
            fields.update(
                action_digest=computed,
                created_by=ctx.principal,
                created_at=self.policy.clock.now().isoformat(),
            )
            bound = ActionIntent.model_validate_json(canonical_json(fields))
            await repo.append(bound, 0)
            await data.append("intent-identity", intent.id, ActionLink(1, target, JsonObject({})))
            await data.append(
                "intent-key", intent.idempotency_key, ActionLink(1, target, JsonObject({}))
            )
            return target

        async def deliver(unit: SecurityUnit, admitted: Ref) -> Ref:
            execution = await (await action_data(unit)).get(
                "intent-execution", admitted.id, admitted.revision
            )
            if execution is None:
                return admitted
            if execution.target != prior_execution:
                raise ExecutionAppeared("The execution changed before its access check.")
            row = await (await unit.repository(Execution)).get(execution.target)
            if (
                row.intent != admitted
                or row.plan != intent.plan
                or row.idempotency_key != intent.idempotency_key
            ):
                raise StorageIntegrity("The stored execution is not bound to the admitted action.")
            return execution.target

        return await governed_write(
            self.policy,
            ctx,
            "intent.admit",
            intent.task,
            command.idempotency_key,
            JsonObject(command.model_dump(mode="json")),
            check,
            write,
            deliver=deliver,
        )
