"""Project immutable model input from the latest governed sufficiency assessment."""

from collections.abc import Mapping
from dataclasses import asdict

from pydantic import TypeAdapter

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    SnapshotConflict,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    ContextBlock,
    ContextPackage,
    JsonObject,
    ModelMessage,
    ModelRequest,
    PolicyDecision,
    ProjectContext,
    TokenUsage,
)
from eaief.model.context_address import context_ref
from eaief.ports import SecurityUnit
from eaief.services.policy.enforcement import authority
from eaief.services.registry.catalog import tenant_ref
from eaief.services.requirements import Requirements
from eaief.services.requirements.intake import require_task
from eaief.services.sources.registry import Sources

from .publication import ContextDestination as ContextDestination
from .publication import publish_package
from .render import render
from .replay import replay
from .selection import select

Result = ContextPackage | ContextBlock


class ContextService:
    """Build a tenant-local lineage. Every accepted input is reread before atomic publication."""

    def __init__(
        self, requirements: Requirements, destinations: Mapping[Ref, ContextDestination]
    ) -> None:
        self.requirements = requirements
        self.policy = requirements.policy
        self.sources = requirements.catalogue.sources
        self.destinations = dict(destinations)

    async def project(self, ctx: RequestContext, command: ProjectContext) -> Result:
        """Return the stored projection or a typed refusal. Callers cannot submit a report."""
        require_task(ctx, command.task)
        if (
            command.tenant != ctx.tenant
            or command.created_by != ctx.principal
            or command.adapter.tenant != ctx.tenant
        ):
            raise InvalidValue("A projection must belong to its caller and tenant.")
        destination = self.destinations.get(command.adapter)
        if destination is None or destination.resource.tenant != ctx.tenant:
            raise ConfigurationError("The context destination is not configured.")
        action = "context.project"
        budget = command.budget or destination.budget
        key = digest([ctx.principal, command.idempotency_key])
        request_key = digest([ctx.principal, ctx.request_id])
        fingerprint = digest(
            [
                asdict(command.task),
                command.stage,
                asdict(command.adapter),
                budget.model_dump(mode="json") if budget else None,
                asdict(destination.resource),
                destination.model,
                destination.tokenizer.model_dump(mode="json"),
                ctx.purpose,
            ]
        )
        async with self.requirements.writes.authorised(ctx, action, command.task, write=False) as (
            unit,
            project,
        ):
            saved = await self._prior(unit, key, request_key, fingerprint)
            initial = None if saved is not None else await select(unit, ctx, command)
            stamp = (await authority(unit, ctx)).stamp

        if saved is not None:
            result = (
                saved
                if isinstance(saved, ContextBlock)
                else await replay(self.requirements, ctx, saved)
            )
            async with self.requirements.writes.authorised(
                ctx, action, command.task, write=True
            ) as (unit, decision):
                await self._prior(unit, key, request_key, fingerprint)
                await self._record(unit, ctx, decision, key, request_key, fingerprint, result)
            return result
        assert initial is not None

        async def refuse(block: ContextBlock) -> Result:
            async with self.requirements.writes.authorised(
                ctx, action, command.task, write=True
            ) as (unit, decision):
                existing = await self._prior(unit, key, request_key, fingerprint)
                if isinstance(existing, ContextBlock):
                    return existing
                if existing is None:
                    await self._record(unit, ctx, decision, key, request_key, fingerprint, block)
            if isinstance(existing, Ref):
                return await replay(self.requirements, ctx, existing)
            return block

        if isinstance(initial, ContextBlock):
            return await refuse(initial)
        if budget is None:
            return await refuse(
                ContextBlock(reason="budget", decision=initial.gate.report.decision)
            )
        unavailable: set[tuple[Ref, str]] = set()
        fences: set[Ref] = set()
        if initial.sources:
            await self.policy.enforce(ctx, "catalogue.resolve", tenant_ref(ctx.tenant))
            retrieval = await self.policy.enforce(
                ctx, "retrieval.query", command.task, supported=frozenset({"verify_acl"})
            )
            for source, locator in initial.sources:
                try:
                    head, epoch = await self.sources.check_locator(
                        ctx, source, locator, verify="verify_acl" in retrieval.obligations
                    )
                except (MissingRecord, PolicyDenied, DeliveryFailed, TimeoutError):
                    unavailable.add((source, locator))
                    continue
                if epoch != project.policy_epoch:
                    raise SnapshotConflict("Source authority changed during projection.")
                fences.add(head)
        async with self.requirements.writes.authorised(ctx, action, command.task, write=False) as (
            unit,
            _,
        ):
            selection = await select(unit, ctx, command, frozenset(unavailable))
            if not isinstance(selection, ContextBlock) and not set(selection.sources) <= set(
                initial.sources
            ):
                raise SnapshotConflict("Gate evidence changed during source verification.")
        if isinstance(selection, ContextBlock):
            return await refuse(selection)
        attributes = JsonObject({"classification": selection.classification})
        try:
            await self.policy.enforce(
                ctx, "egress.model", destination.resource, attributes=attributes
            )
        except PolicyDenied as denial:
            await self._confirmed_denial(ctx, command, denial)
            return await refuse(
                ContextBlock(reason="egress", decision=selection.gate.report.decision)
            )
        request = ModelRequest(
            model=destination.model,
            classification=selection.classification,
            messages=(ModelMessage(role="user", content=render(selection, selection.items)),),
        )
        total = await destination.local_count_tokens(ctx, request)
        if total.count is None:
            return await refuse(
                ContextBlock(reason="unknown_count", decision=selection.gate.report.decision)
            )
        if budget.maximum is not None and total.count > budget.maximum:
            return await refuse(
                ContextBlock(
                    reason="budget",
                    decision=selection.gate.report.decision,
                    shortfall=TokenUsage(
                        basis=total.basis,
                        count=total.count - budget.maximum,
                        estimator=total.estimator,
                    ),
                )
            )
        outcome: Result | Ref | None = None

        async def publish(unit: SecurityUnit, decision: PolicyDecision) -> None:
            nonlocal outcome
            if decision.effect != "permit" or decision.obligations:
                return
            if (
                await authority(unit, ctx)
            ).stamp != stamp or decision.policy_epoch != project.policy_epoch:
                raise SnapshotConflict("Projection authority changed.")
            for head in fences:
                if not await Sources.locator_current(unit, head):
                    raise SnapshotConflict("A source changed before publication.")
            if await select(unit, ctx, command, frozenset(unavailable)) != selection:
                raise SnapshotConflict("The gate or witness changed before publication.")
            stored = await self._prior(unit, key, request_key, fingerprint)
            if isinstance(stored, ContextBlock):
                outcome = stored
                return
            if isinstance(stored, Ref):
                outcome = stored
                return
            package = await publish_package(
                unit, self.policy, ctx, command, selection, destination, budget, total, decision
            )
            await self._record(unit, ctx, project, key, request_key, fingerprint, package)
            outcome = package

        try:
            await self.policy.enforce(
                ctx,
                "egress.model",
                destination.resource,
                attributes=attributes,
                publish_context=publish,
            )
        except PolicyDenied as denial:
            await self._confirmed_denial(ctx, command, denial)
            return await refuse(
                ContextBlock(reason="egress", decision=selection.gate.report.decision)
            )
        if outcome is None:
            raise StorageConflict("The projection did not commit.")
        return (
            await replay(self.requirements, ctx, outcome) if isinstance(outcome, Ref) else outcome
        )

    async def _confirmed_denial(
        self, ctx: RequestContext, command: ProjectContext, denial: PolicyDenied
    ) -> None:
        """Only an actual policy denial may bind a durable blocked outcome."""
        if denial.decision is not None:
            async with self.requirements.writes.authorised(
                ctx, "context.project", command.task, write=False
            ) as (unit, _):
                try:
                    record = await (await unit.repository(PolicyDecision)).get(
                        Ref("policy_decision", denial.decision, 1, ctx.tenant)
                    )
                except MissingRecord:
                    pass
                else:
                    if record.effect == "deny" and record.action == "egress.model":
                        return
        raise SnapshotConflict("No egress decision was committed for this projection.")

    @staticmethod
    async def _prior(
        unit: SecurityUnit, key: str, request_key: str, fingerprint: str
    ) -> Ref | ContextBlock | None:
        state = await unit.security()
        result: Ref | ContextBlock | None = None
        for namespace, identifier in (
            ("context-request", key),
            ("context-request-id", request_key),
        ):
            saved = await state.get(namespace, identifier)
            if saved is None:
                continue
            raw = saved.unpack()
            if raw["fingerprint"] != fingerprint:
                raise StorageConflict("The request is bound to different projection inputs.")
            current: Ref | ContextBlock = (
                ContextBlock.model_validate_json(canonical_json(raw["block"]))
                if "block" in raw
                else TypeAdapter(Ref).validate_json(canonical_json(raw["package"]))
            )
            if result is not None and current != result:
                raise StorageConflict("The request identities name different prior results.")
            result = current
        return result

    async def _record(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        decision: PolicyDecision,
        key: str,
        request_key: str,
        fingerprint: str,
        result: Result,
    ) -> None:
        binding = JsonObject(
            {"fingerprint": fingerprint, "block": result.model_dump(mode="json")}
            if isinstance(result, ContextBlock)
            else {"fingerprint": fingerprint, "package": asdict(context_ref(result))}
        )
        state = await unit.security()
        inserted = False
        for namespace, identifier in (
            ("context-request", key),
            ("context-request-id", request_key),
        ):
            if await state.get(namespace, identifier) is None:
                await state.put(namespace, identifier, binding)
                inserted = True
        if inserted:
            await self.policy.change_record(unit, ctx, decision, binding)
