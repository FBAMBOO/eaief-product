"""Read stored context under the task, package and each source's present permissions."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from pydantic import TypeAdapter

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    DeliveryFailed,
    MissingRecord,
    PolicyDenied,
    SnapshotConflict,
    StorageIntegrity,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    ContextItem,
    ContextPackage,
    EmbeddingSegment,
    InformationObject,
    JsonObject,
    KnowledgeSelection,
    KnowledgeSelector,
    ModelInputRecord,
    ModelObservation,
    PolicyDecision,
    TokenUsage,
)
from eaief.model.context import ContextConflict, ContextItemState, ContextOmission
from eaief.model.object_access import readable
from eaief.ports import SecurityUnit
from eaief.ports.context_storage import StoredContext, context_data
from eaief.ports.source_storage import source_data
from eaief.services.catalog.witnesses import audience, bound_witness
from eaief.services.policy.enforcement import authority
from eaief.services.requirements import Requirements
from eaief.services.retrieval.embedding import read_embedding_segments
from eaief.services.sources.objects import object_head
from eaief.services.sources.registry import Sources

Location = tuple[Ref, str]

if TYPE_CHECKING:
    from .differences import DiffView


@dataclass(frozen=True)
class _ReadCheck:
    reference: Ref
    stamp: tuple[str | None, str | None]
    locations: dict[tuple[Ref, str | None], Location]
    permits: dict[Location, tuple[Ref, Ref]]


@dataclass(frozen=True)
class VisibleItem:
    position: int
    item: ContextItem
    source: Ref
    access_decision: Ref
    capture_decision: Ref


@dataclass(frozen=True)
class PackageView:
    reference: Ref
    task: Ref
    header: JsonObject
    items: tuple[VisibleItem | ContextItemState, ...]
    verification: Literal["verified", "not verifiable: erased item", "withheld"]
    invalidated: bool


@dataclass(frozen=True)
class CallView:
    input_record: Ref
    input_digest: str | None
    observation: Ref
    state: str
    prompt_tokens: TokenUsage
    completion_tokens: TokenUsage


@dataclass(frozen=True)
class SelectorView:
    """One selector's outcome. A refusal's code reads `knowledge_notice` without full access."""

    selector: KnowledgeSelector
    outcome: Literal["used", "empty", "refused"]
    item: Ref | None = None
    reason: str | None = None
    decision: Ref | None = None


@dataclass(frozen=True)
class SelectionView:
    reference: Ref
    stage: str
    profile: Ref | None
    context: Ref | None
    rows: tuple[SelectorView, ...]


async def _locations(
    unit: SecurityUnit, ctx: RequestContext, stored: StoredContext
) -> dict[tuple[Ref, str | None], Location]:
    view = await audience(unit, ctx)
    repo = await unit.repository(InformationObject)
    sources = await source_data(unit)
    locations: dict[tuple[Ref, str | None], Location] = {}
    for segment in stored.segments:
        obj = await repo.get(segment.object_ref)
        loc = obj.provenance.source, obj.provenance.locator
        if segment.item is None:
            # The tombstone destroys the bytes. It does not confer a right to learn the item's state.
            head = await object_head(sources, *loc)
            if (
                head is None
                or head.withheld
                or head.object_ref.id != obj.id
                or not readable(view, obj)
                or not readable(view, await repo.get(head.object_ref))
            ):
                continue
        else:
            part = EmbeddingSegment(object_ref=segment.object_ref, locator=segment.locator)
            (content,) = await read_embedding_segments(unit, ctx, (part,))
            if content is None or content.classification != segment.item.classification:
                continue
        locations[segment.evidence, segment.locator] = loc
    header = stored.header.unpack()
    omissions = TypeAdapter(tuple[ContextOmission, ...]).validate_json(
        canonical_json(header.get("omissions", []))
    )
    known = TypeAdapter(datetime).validate_json(canonical_json(header["known_at"]))
    for omission in omissions:
        if omission.visible and omission.evidence:
            try:
                witness = await bound_witness(unit, view, omission.evidence, known)
            except MissingRecord:
                continue
            locations[omission.evidence, None] = (
                witness.obj.provenance.source,
                witness.obj.provenance.locator,
            )
    return locations


@dataclass(frozen=True)
class AssessmentInput:
    observation: ModelObservation
    model_input: ModelInputRecord
    package: ContextPackage | None
    view: PackageView


class ContextInspector:
    """Task-scoped reads. Every response rechecks package and source access."""

    def __init__(self, requirements: Requirements) -> None:
        self.requirements = requirements

    @asynccontextmanager
    async def _read(
        self, ctx: RequestContext, task: Ref, target: Ref
    ) -> AsyncIterator[tuple[SecurityUnit, PolicyDecision]]:
        if task.kind != "task" or task.tenant != ctx.tenant or target.tenant != ctx.tenant:
            raise MissingRecord("Context unavailable.")
        try:
            task_permit = await self.requirements.policy.enforce(ctx, "context.read", task)
            async with self.requirements.writes.authorised(
                ctx, "context.read", target, write=False
            ) as result:
                unit, _ = result
                current = await authority(unit, ctx)
                binding = await (await unit.security()).get("identity-decision", task_permit.id)
                if (
                    current.address != task_permit.policy_epoch
                    or binding is None
                    or binding.unpack().get("binding") != current.binding
                ):
                    raise SnapshotConflict("Task read authority changed during the read.")
                yield result
        except (PolicyDenied, MissingRecord):
            raise MissingRecord("Context unavailable.") from None

    async def _prepare(self, ctx: RequestContext, task: Ref, reference: Ref) -> _ReadCheck:
        async with self._read(ctx, task, reference) as (unit, _):
            data = await context_data(unit)
            if await data.task(reference) != task:
                raise MissingRecord("Context unavailable.")
            stamp = (await authority(unit, ctx)).stamp
            stored = await data.snapshot(reference)
            locations = await _locations(unit, ctx, stored)
        permits: dict[Location, tuple[Ref, Ref]] = {}
        if locations:
            try:
                retrieval = await self.requirements.policy.enforce(
                    ctx, "retrieval.query", task, supported=frozenset({"verify_acl"})
                )
            except PolicyDenied:
                retrieval = None
            if retrieval:
                for loc in set(locations.values()):
                    try:
                        (
                            head,
                            decision,
                        ) = await self.requirements.catalogue.sources.check_locator_access(
                            ctx, *loc, verify="verify_acl" in retrieval.obligations
                        )
                    except (MissingRecord, PolicyDenied, DeliveryFailed, TimeoutError):
                        continue
                    if decision.policy_epoch != stamp[0]:
                        raise SnapshotConflict("Source authority changed during the read.")
                    permits[loc] = (
                        head,
                        Ref("policy_decision", decision.id, decision.revision, ctx.tenant),
                    )
        return _ReadCheck(reference, stamp, locations, permits)

    async def _finish(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        check: _ReadCheck,
        stored: StoredContext | None = None,
    ) -> PackageView:
        if (await authority(unit, ctx)).stamp != check.stamp:
            raise SnapshotConflict("Reader authority changed during the read.")
        if stored is None:
            stored = await (await context_data(unit)).snapshot(check.reference)
        current = await _locations(unit, ctx, stored)
        admitted = {}
        for evidence, loc in current.items():
            if (
                check.locations.get(evidence) == loc
                and loc in check.permits
                and await Sources.locator_current(unit, check.permits[loc][0])
            ):
                admitted[evidence] = loc[0], check.permits[loc][1]
        invalidated = await (await unit.security()).get(
            "context-invalidated", digest(asdict(check.reference))
        )
        objects = await unit.repository(InformationObject)
        captured = {
            s.object_ref for s in stored.segments if s.item and (s.evidence, s.locator) in admitted
        }
        capture_decisions = {
            ref: (await objects.get(ref)).provenance.access_decision for ref in captured
        }
        return _project(stored, admitted, capture_decisions, invalidated is not None)

    async def prepare_read(
        self, ctx: RequestContext, task: Ref, reference: Ref
    ) -> Callable[[SecurityUnit], Awaitable[tuple[PackageView, StoredContext]]]:
        """Recheck the same immutable manifest used to resolve the delivery dependencies."""
        check = await self._prepare(ctx, task, reference)

        async def resolve(unit: SecurityUnit) -> tuple[PackageView, StoredContext]:
            stored = await (await context_data(unit)).snapshot(reference)
            return await self._finish(unit, ctx, check, stored), stored

        return resolve

    async def reopen(self, ctx: RequestContext, task: Ref, reference: Ref) -> PackageView:
        check = await self._prepare(ctx, task, reference)
        async with self._read(ctx, task, reference) as (unit, _):
            return await self._finish(unit, ctx, check)

    async def prepare_assessment(
        self, ctx: RequestContext, task: Ref, observation: Ref, *, withholds: bool = False
    ) -> Callable[[SecurityUnit], Awaitable[AssessmentInput]]:
        """Bind access decisions once and recheck stored inputs in each consuming transaction.

        The output of a call whose package holds an erased item is refused, as every other read of
        it is (229.36). Only the delivery gate passes `withholds`: it returns no text, and records
        such a result as not verifiable.
        """
        if observation.kind != "model_observation" or observation.tenant != ctx.tenant:
            raise MissingRecord("Assessment input unavailable.")
        async with self._read(ctx, task, observation) as (unit, _):
            observed = await (await unit.repository(ModelObservation)).get(observation)
            record = await (await unit.repository(ModelInputRecord)).get(observed.input_record)
            if (
                record.context is None
                or await (await context_data(unit)).task(record.context) != task
            ):
                raise MissingRecord("Assessment input unavailable.")
        if observed.call is None or record.context is None or observed.call.classification is None:
            raise MissingRecord("Assessment requires a classified context-backed observation.")
        assess = await self.requirements.policy.enforce(
            ctx, "verification.assess", task, bind_identity=True
        )
        permit = await self.requirements.policy.enforce(
            ctx,
            "observation.read",
            observation,
            attributes=JsonObject({"classification": observed.call.classification}),
            bind_identity=True,
        )
        if observed.call.state == "incomplete" or observed.output is None:
            raise MissingRecord("This observation has no terminal output to assess.")
        check = await self._prepare(ctx, task, record.context)

        async def resolve(unit: SecurityUnit) -> AssessmentInput:
            current = await authority(unit, ctx)
            state = await unit.security()
            for decision in (assess, permit):
                binding = await state.get("identity-decision", decision.id)
                if (
                    current.address != decision.policy_epoch
                    or binding is None
                    or binding.unpack().get("binding") != current.binding
                ):
                    raise SnapshotConflict("Assessment read authority changed during the read.")
            obs = await (await unit.repository(ModelObservation)).get(observation)
            inp = await (await unit.repository(ModelInputRecord)).get(obs.input_record)
            view = await self._finish(unit, ctx, check)
            # The view alone does not say it: a masked package reads as withheld, erased or not.
            if not withholds and await (await context_data(unit)).erased(view.reference):
                raise MissingRecord("Assessment input unavailable.")
            if (
                obs != observed
                or inp != record
                or view.task != task
                or view.reference != inp.context
            ):
                raise SnapshotConflict("Assessment inputs changed during the read.")
            package = None
            if view.verification == "verified":
                header = view.header.unpack()
                if obs.call is None or header.get("classification") != obs.call.classification:
                    raise MissingRecord("Observation and package classifications differ.")
                # Omission/conflict metadata may be redacted under present authority.
                header.pop("digest", None)
                header["items"] = [
                    i.item.model_dump(mode="json") for i in view.items if isinstance(i, VisibleItem)
                ]
                package = ContextPackage.model_validate_json(canonical_json(header))
            return AssessmentInput(obs, inp, package, view)

        return resolve

    @asynccontextmanager
    async def for_assessment(
        self, ctx: RequestContext, task: Ref, observation: Ref
    ) -> AsyncIterator[tuple[SecurityUnit, AssessmentInput]]:
        resolve = await self.prepare_assessment(ctx, task, observation)
        async with self._read(ctx, task, observation) as (unit, _):
            yield unit, await resolve(unit)

    async def selections(self, ctx: RequestContext, task: Ref) -> tuple[SelectionView, ...]:
        """Each projection's selections. Refusal codes and items need every item of its package.

        A reader who may not see the whole package learns only that a slot was used, empty or
        refused (245.5). The policy decision behind a denial also needs `policy.explain`.
        """
        records: list[KnowledgeSelection] = []
        async with self._read(ctx, task, task) as (unit, _):
            repo = await unit.repository(KnowledgeSelection)
            head = await (await unit.security()).get("knowledge-selection", task.id)
            reference = (
                TypeAdapter(Ref).validate_json(canonical_json(head.unpack())) if head else None
            )
            while reference is not None:
                record = await repo.get(reference)
                if record.task != task:
                    raise StorageIntegrity("A knowledge selection names another task.")
                records.append(record)
                reference = record.previous
        complete: dict[Ref, bool] = {}
        for record in records:
            if record.context is not None and record.context not in complete:
                try:
                    view = await self.reopen(ctx, task, record.context)
                except MissingRecord:
                    complete[record.context] = False
                else:
                    complete[record.context] = view.verification == "verified" and all(
                        isinstance(item, VisibleItem) for item in view.items
                    )
        found = []
        for record in reversed(records):
            disclosed = record.context is not None and complete[record.context]
            rows = []
            for row in record.rows:
                decision = row.decision if disclosed else None
                if decision is not None:
                    try:
                        await self.requirements.policy.enforce(ctx, "policy.explain", decision)
                    except PolicyDenied:
                        decision = None
                rows.append(
                    SelectorView(
                        row.selector,
                        row.outcome,
                        row.item if disclosed else None,
                        None
                        if row.reason is None
                        else row.reason
                        if disclosed
                        else "knowledge_notice",
                        decision,
                    )
                )
            found.append(
                SelectionView(
                    Ref("other_registered", record.id, record.revision, record.tenant),
                    record.stage,
                    record.profile,
                    record.context,
                    tuple(rows),
                )
            )
        return tuple(found)

    async def versions(self, ctx: RequestContext, task: Ref) -> tuple[Ref, ...]:
        async with self._read(ctx, task, task) as (unit, _):
            refs = await (await context_data(unit)).versions(task)
        visible = []
        for ref in refs:
            try:
                async with self._read(ctx, task, ref) as (unit, _):
                    if (await (await context_data(unit)).snapshot(ref)).task == task:
                        visible.append(ref)
            except MissingRecord:
                continue
        return tuple(visible)

    async def from_input(self, ctx: RequestContext, task: Ref, record: Ref) -> PackageView:
        async with self._read(ctx, task, record) as (unit, _):
            context = (await (await unit.repository(ModelInputRecord)).get(record)).context
        if context is None:
            raise MissingRecord("Context unavailable.")
        return await self.reopen(ctx, task, context)

    async def diff(self, ctx: RequestContext, task: Ref, previous: Ref, current: Ref) -> "DiffView":
        from .differences import disclose, read_changes

        before = await self._prepare(ctx, task, previous)
        after = before if previous == current else await self._prepare(ctx, task, current)
        async with self._read(ctx, task, current) as (unit, _):
            old = await self._finish(unit, ctx, before)
            new = old if before is after else await self._finish(unit, ctx, after)
            changes = await read_changes(unit, previous, current)
        return disclose(old, new, changes)

    async def calls(self, ctx: RequestContext, task: Ref, package: Ref) -> tuple[CallView, ...]:
        async with self._read(ctx, task, package) as (unit, _):
            data = await context_data(unit)
            if (await data.snapshot(package)).task != task:
                raise MissingRecord("Context unavailable.")
            refs = await data.inputs(package)
        result = []
        for record, observation in refs:
            try:
                async with self._read(ctx, task, record) as (unit, _):
                    inp = await (await unit.repository(ModelInputRecord)).get(record)
                async with self._read(ctx, task, observation) as (unit, _):
                    obs = await (await unit.repository(ModelObservation)).get(observation)
                if obs.call:
                    await self.requirements.policy.enforce(
                        ctx,
                        "observation.read",
                        observation,
                        attributes=JsonObject({"classification": obs.call.classification}),
                    )
            except (MissingRecord, PolicyDenied):
                continue
            if inp.context == package and obs.input_record == record and obs.call:
                result.append(
                    CallView(
                        record,
                        inp.input_digest,
                        observation,
                        obs.call.state,
                        obs.call.prompt_tokens,
                        obs.call.completion_tokens,
                    )
                )
        return tuple(result)


def _project(
    stored: StoredContext,
    admitted: dict[tuple[Ref, str | None], tuple[Ref, Ref]],
    capture_decisions: dict[Ref, Ref],
    invalidated: bool,
) -> PackageView:
    disclosed = {ref for ref, _ in admitted}
    items: list[VisibleItem | ContextItemState] = []
    for position, segment in enumerate(stored.segments):
        access = admitted.get((segment.evidence, segment.locator))
        if access is None:
            items.append(ContextItemState(position=position, state="withheld"))
        elif segment.item is None:
            items.append(ContextItemState(position=position, state="erased"))
        else:
            items.append(
                VisibleItem(position, segment.item, *access, capture_decisions[segment.object_ref])
            )
    header = stored.header.unpack()
    omissions = TypeAdapter(tuple[ContextOmission, ...]).validate_json(
        canonical_json(header.get("omissions", []))
    )
    conflicts = TypeAdapter(tuple[ContextConflict, ...]).validate_json(
        canonical_json(header.get("conflicts", []))
    )
    if "omissions" in header:
        header["omissions"] = [
            o.model_dump(mode="json")
            for o in omissions
            if o.visible and (o.evidence is None or (o.evidence, None) in admitted)
        ]
    if "conflicts" in header:
        header["conflicts"] = [
            ContextConflict(requirement=g.requirement, sides=visible).model_dump(mode="json")
            for g in conflicts
            if len(visible := tuple(r for r in g.sides if r in disclosed)) >= 2
        ]
    masked = any(isinstance(item, ContextItemState) and item.state == "withheld" for item in items)
    if masked:
        header.pop("classification", None)
    return PackageView(
        stored.reference,
        stored.task,
        JsonObject(header),
        tuple(items),
        "withheld"
        if masked
        else "verified"
        if stored.complete is not None
        else "not verifiable: erased item",
        invalidated,
    )
