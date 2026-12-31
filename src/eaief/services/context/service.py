"""Project immutable model input from the latest governed sufficiency assessment."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING

from pydantic import JsonValue, TypeAdapter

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
    ContextItem,
    ContextPackage,
    JsonObject,
    KnowledgeSelection,
    PolicyDecision,
    ProjectContext,
    SelectedKnowledge,
)
from eaief.model.context_address import context_ref
from eaief.model.verification import CitationQuestion
from eaief.ports import SecurityUnit
from eaief.ports.context_call import PreparedContext
from eaief.services.policy.destinations import destination_levels
from eaief.services.policy.enforcement import authority
from eaief.services.registry.catalog import tenant_ref
from eaief.services.requirements import Requirements
from eaief.services.requirements.intake import require_task
from eaief.services.sources.registry import Sources

from .calls import InputReproduction, prepare, reproduce
from .differences import DiffView
from .inspection import ContextInspector, PackageView, SelectionView
from .invalidation import Reason
from .knowledge import (
    Configured,
    Contribution,
    configured,
    contribute,
    locations,
    merge,
    redeem,
    require_unchanged,
)
from .planning import ceiling_filter, fit, highest
from .publication import ContextDestination as ContextDestination
from .publication import publish_package
from .replay import replay
from .selection import select
from .strategies import COMPRESSION, ORDER, Strategies

if TYPE_CHECKING:
    from eaief.services.knowledge.use import KnowledgeUse

Result = ContextPackage | ContextBlock


@dataclass(frozen=True)
class Projection:
    """A stored projection and the record of what the profile's selectors contributed.

    The record is absent when the build was refused before any selector was tried, and for a
    projection stored before selections were recorded.
    """

    result: Result
    selection: Ref | None = None
    selection_digest: str | None = None

    @property
    def recorded(self) -> tuple[tuple[Ref, str], ...]:
        if self.selection is None or self.selection_digest is None:
            return ()
        return ((self.selection, self.selection_digest),)


@dataclass(frozen=True)
class _Prior:
    result: Ref | ContextBlock
    selection: Ref | None


def _place(location: tuple[Ref, str]) -> tuple[str, int, str]:
    return location[0].id, location[0].revision, location[1]


class ContextService:
    """Build a tenant-local lineage. Every accepted input is reread before atomic publication."""

    def __init__(
        self,
        requirements: Requirements,
        destinations: Mapping[Ref, ContextDestination],
        knowledge: "KnowledgeUse | None" = None,
    ) -> None:
        self.requirements = requirements
        self.policy = requirements.policy
        self.sources = requirements.catalogue.sources
        self.destinations = dict(destinations)
        self.knowledge = knowledge
        self.inspector = ContextInspector(requirements)

    async def reopen(self, ctx: RequestContext, task: Ref, reference: Ref) -> PackageView:
        return await self.inspector.reopen(ctx, task, reference)

    async def diff(self, ctx: RequestContext, task: Ref, previous: Ref, current: Ref) -> DiffView:
        return await self.inspector.diff(ctx, task, previous, current)

    async def selections(self, ctx: RequestContext, task: Ref) -> tuple[SelectionView, ...]:
        """What each projection of the task took from the profile's selectors, oldest first."""
        return await self.inspector.selections(ctx, task)

    async def invalidate(self, ctx: RequestContext, cause: Ref, reason: Reason) -> tuple[Ref, ...]:
        """Invalidate indexed dependants through a governed, idempotent write.

        A lost evidence record, object or source also tells who relied on knowledge resting on it.
        """
        from eaief.services.knowledge.footing import lose
        from eaief.services.knowledge.records import Writer

        if cause.tenant != ctx.tenant:
            raise MissingRecord("Context dependency unavailable.")

        async def apply(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
            writer = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
            changed = await lose(writer, cause, reason)
            return JsonObject({"affected": [asdict(r) for r in changed]})

        result = await self.policy.change_governed(
            ctx,
            "admin.context.invalidate",
            cause,
            JsonObject({"cause": asdict(cause), "reason": reason}),
            apply,
        )
        return TypeAdapter(tuple[Ref, ...]).validate_json(
            canonical_json(result.unpack()["affected"])
        )

    async def prepare_context(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        adapter: Ref,
        package: Ref,
        resource: Ref,
        model: str,
    ) -> PreparedContext:
        return await prepare(
            self.requirements,
            self.destinations,
            ctx,
            task,
            stage,
            adapter,
            package,
            resource,
            model,
        )

    async def prepare_citation(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        adapter: Ref,
        package: Ref,
        resource: Ref,
        model: str,
        question: CitationQuestion,
    ) -> PreparedContext:
        from .citation_call import prepare_citation

        destination = self.destinations.get(adapter)
        if (
            adapter.tenant != ctx.tenant
            or destination is None
            or destination.resource != resource
            or destination.model != model
        ):
            raise MissingRecord("Verification destination unavailable.")
        return await prepare_citation(self, ctx, task, stage, package, question)

    async def reproduce(self, ctx: RequestContext, task: Ref, record: Ref) -> InputReproduction:
        return await reproduce(self.requirements, ctx, task, record)

    async def project(self, ctx: RequestContext, command: ProjectContext) -> Result:
        """Return the stored projection or a typed refusal. Callers cannot submit a report."""
        return (await self.projection(ctx, command)).result

    async def projection(self, ctx: RequestContext, command: ProjectContext) -> Projection:
        """Project and name the record of the profile's knowledge selections (249.6)."""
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
        options: dict[str, JsonValue] = {}
        if destination.order != ORDER or destination.compression != COMPRESSION:
            options["strategies"] = [
                identity.model_dump(mode="json")
                for identity in (destination.order, destination.compression)
            ]
        if destination.output_schema is not None:
            options["output_schema"] = destination.output_schema.unpack()
        async with self.requirements.writes.authorised(ctx, action, command.task, write=False) as (
            unit,
            project,
        ):
            plan = await configured(unit, command.task)
            if plan.selectors:
                options["knowledge"] = [s.model_dump(mode="json") for s in plan.selectors]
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
                    *([options] if options else []),
                ]
            )
            saved = await self._prior(unit, key, request_key, fingerprint)
            initial = None if saved is not None else await select(unit, ctx, command)
            witnesses = (
                await locations(unit, plan.selectors)
                if initial is not None and not isinstance(initial, ContextBlock)
                else set()
            )
            stamp = (await authority(unit, ctx)).stamp

        if saved is not None:
            result = await self._redeem(ctx, command.task, saved)
            async with self.requirements.writes.authorised(
                ctx, action, command.task, write=True
            ) as (unit, decision):
                await self._prior(unit, key, request_key, fingerprint)
                await self._record(
                    unit,
                    ctx,
                    decision,
                    key,
                    request_key,
                    fingerprint,
                    result.result,
                    saved.selection,
                )
            return result
        assert initial is not None
        if plan.selectors and self.knowledge is None:
            raise ConfigurationError("The profile selects knowledge but no reader is configured.")
        rows: tuple[SelectedKnowledge, ...] | None = None

        async def refuse(block: ContextBlock) -> Projection:
            async with self.requirements.writes.authorised(
                ctx, action, command.task, write=True
            ) as (unit, decision):
                existing = await self._prior(unit, key, request_key, fingerprint)
                if existing is None:
                    made = await self._select(unit, ctx, command, plan, rows, None)
                    projected = Projection(block, *made)
                    await self._record(
                        unit, ctx, decision, key, request_key, fingerprint, block, made[0]
                    )
                    return projected
            return await self._redeem(ctx, command.task, existing)

        if isinstance(initial, ContextBlock):
            return await refuse(initial)
        if budget is None:
            return await refuse(
                ContextBlock(reason="budget", decision=initial.gate.report.decision)
            )
        unavailable: set[tuple[Ref, str]] = set()
        fences: set[Ref] = set()
        heads: dict[tuple[Ref, str], Ref | None] = {}
        wanted = tuple(dict.fromkeys((*initial.sources, *sorted(witnesses, key=_place))))
        if wanted:
            await self.policy.enforce(ctx, "catalogue.resolve", tenant_ref(ctx.tenant))
            retrieval = await self.policy.enforce(
                ctx, "retrieval.query", command.task, supported=frozenset({"verify_acl"})
            )
            for source, locator in wanted:
                try:
                    head, epoch = await self.sources.check_locator(
                        ctx, source, locator, verify="verify_acl" in retrieval.obligations
                    )
                except (MissingRecord, PolicyDenied, DeliveryFailed, TimeoutError):
                    unavailable.add((source, locator))
                    heads[source, locator] = None
                    continue
                if epoch != project.policy_epoch:
                    raise SnapshotConflict("Source authority changed during projection.")
                heads[source, locator] = head
                if (source, locator) in initial.sources:
                    fences.add(head)
        async with self.requirements.writes.authorised(ctx, action, command.task, write=False) as (
            unit,
            _,
        ):
            lattice, levels = await destination_levels(unit, ctx, destination.resource)
            selection = await select(unit, ctx, command, frozenset(unavailable), levels)
            if not isinstance(selection, ContextBlock) and not set(selection.sources) <= set(
                initial.sources
            ):
                raise SnapshotConflict("Gate evidence changed during source verification.")
        if isinstance(selection, ContextBlock):
            return await refuse(selection)
        verified = selection
        known = selection.gate.publication
        found: list[Contribution] = []
        outcomes = []
        for selector in plan.selectors:
            assert self.knowledge is not None
            outcome_row, contribution = await contribute(
                self.knowledge, ctx, command.task, selector, known.as_of, known.known_at, heads
            )
            outcomes.append(outcome_row)
            if contribution is not None:
                found.append(contribution)
                fences.update(h for place in contribution.locations if (h := heads[place]))
        rows = tuple(outcomes)
        contributions = tuple(found)
        selection = merge(selection, contributions, levels)
        classified = ceiling_filter(selection.items, levels) if levels is not None else ((), ())
        if isinstance(classified, ContextItem):
            level = classified.classification
        else:
            kept, omitted = classified
            accepted = highest(kept, lattice)
            if accepted is None:
                return await refuse(
                    ContextBlock(reason="classification", decision=selection.gate.report.decision)
                )
            level = accepted
            selection = replace(
                selection,
                items=kept,
                omissions=(*selection.omissions, *omitted),
                classification=level,
            )
        attributes = JsonObject({"classification": level})
        try:
            await self.policy.enforce(
                ctx, "egress.model", destination.resource, attributes=attributes
            )
        except PolicyDenied as denial:
            await self._confirmed_denial(ctx, command, denial)
            return await refuse(
                ContextBlock(
                    reason="classification" if isinstance(classified, ContextItem) else "egress",
                    decision=selection.gate.report.decision,
                )
            )
        if levels is None or isinstance(classified, ContextItem):
            return await refuse(
                ContextBlock(reason="classification", decision=selection.gate.report.decision)
            )
        strategies = Strategies.load(destination.order, destination.compression)
        counter = destination.local_count_tokens
        if destination.remote_counter is not None:
            counter = destination.remote_counter.for_build(
                command.task, command.stage, destination.resource, project.policy_epoch
            )
        try:
            fitted = await fit(
                ctx,
                selection,
                budget,
                lattice,
                destination.model,
                counter,
                destination.estimator,
                strategies,
                destination.output_schema,
            )
        except PolicyDenied as denial:
            await self._confirmed_denial(ctx, command, denial)
            return await refuse(
                ContextBlock(reason="egress", decision=selection.gate.report.decision)
            )
        if isinstance(fitted, ContextBlock):
            return await refuse(fitted)
        selection, total = fitted
        attributes = JsonObject({"classification": selection.classification})
        outcome: Projection | _Prior | None = None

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
            if await select(unit, ctx, command, frozenset(unavailable), levels) != verified:
                raise SnapshotConflict("The gate or witness changed before publication.")
            stored = await self._prior(unit, key, request_key, fingerprint)
            if stored is not None:
                outcome = stored
                return
            if contributions:
                assert self.knowledge is not None
                await require_unchanged(
                    unit,
                    self.knowledge,
                    ctx,
                    decision.policy_epoch,
                    contributions,
                    known.as_of,
                    known.known_at,
                )
            package = await publish_package(
                unit,
                self.policy,
                ctx,
                command,
                selection,
                destination,
                budget,
                total,
                decision,
                frozenset(unavailable),
            )
            made = await self._select(unit, ctx, command, plan, rows, context_ref(package))
            await self._record(unit, ctx, project, key, request_key, fingerprint, package, made[0])
            outcome = Projection(package, *made)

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
        if isinstance(outcome, _Prior):
            return await self._redeem(ctx, command.task, outcome)
        return outcome

    async def _redeem(self, ctx: RequestContext, task: Ref, saved: _Prior) -> Projection:
        """Return a stored projection under today's permissions, each used item admitted again."""
        record = None
        if saved.selection is not None:
            async with self.requirements.writes.authorised(
                ctx, "context.project", task, write=False
            ) as (unit, _):
                record = await (await unit.repository(KnowledgeSelection)).get(saved.selection)
        result: Result
        if isinstance(saved.result, ContextBlock):
            result = saved.result
        else:
            if record is not None and any(row.item is not None for row in record.rows):
                if self.knowledge is None:
                    raise ConfigurationError("The stored projection needs a knowledge reader.")
                await redeem(self.knowledge, ctx, task, record.rows)
            result = await replay(self.requirements, ctx, saved.result)
        return Projection(result, saved.selection, record.digest if record else None)

    async def _select(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        command: ProjectContext,
        plan: Configured,
        rows: tuple[SelectedKnowledge, ...] | None,
        package: Ref | None,
    ) -> tuple[Ref | None, str | None]:
        """Append the selection record in the transaction that stores its projection."""
        if rows is None:
            return None, None
        state = await unit.security()
        head = await state.get("knowledge-selection", command.task.id)
        record = KnowledgeSelection(
            id=self.policy.ids.new("kns"),
            revision=1,
            tenant=ctx.tenant,
            created_at=self.policy.clock.now(),
            created_by=ctx.principal,
            task=command.task,
            stage=command.stage,
            profile=plan.profile,
            rows=rows,
            context=package,
            previous=(
                TypeAdapter(Ref).validate_json(canonical_json(head.unpack())) if head else None
            ),
        )
        await (await unit.repository(KnowledgeSelection)).append(record, 0)
        reference = Ref("other_registered", record.id, 1, ctx.tenant)
        await state.put("knowledge-selection", command.task.id, JsonObject(asdict(reference)))
        return reference, record.digest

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
    ) -> _Prior | None:
        state = await unit.security()
        result: _Prior | None = None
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
            current = _Prior(
                ContextBlock.model_validate_json(canonical_json(raw["block"]))
                if "block" in raw
                else TypeAdapter(Ref).validate_json(canonical_json(raw["package"])),
                TypeAdapter(Ref).validate_json(canonical_json(raw["selection"]))
                if "selection" in raw
                else None,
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
        selection: Ref | None,
    ) -> None:
        raw: dict[str, JsonValue] = {"fingerprint": fingerprint}
        if isinstance(result, ContextBlock):
            raw["block"] = result.model_dump(mode="json")
        else:
            raw["package"] = asdict(context_ref(result))
        if selection is not None:
            raw["selection"] = asdict(selection)
        binding = JsonObject(raw)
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
