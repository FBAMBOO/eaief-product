"""Run bounded, budgeted retrieval for open requirements with the caller's authority."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from typing import Literal, TypeAlias

from pydantic import JsonValue, TypeAdapter

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.clock import as_utc
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    BudgetRefused,
    ConfigurationError,
    InvalidValue,
    SnapshotConflict,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    BudgetObservation,
    BudgetQuantity,
    EnrichmentRound,
    EnrichmentRun,
    EvaluateGate,
    Gap,
    JsonObject,
    Lease,
    Requirement,
    Reservation,
    RetrievalPlan,
    RetrievalResult,
    SufficiencyReport,
    TaskSpecification,
    WorkflowRun,
)
from eaief.model.budget import Basis, BudgetSpend, Dimension
from eaief.ports import SecurityUnit
from eaief.ports.storage import require_lease
from eaief.ports.workflow_storage import workflow_data
from eaief.services.budget import BudgetLedger
from eaief.services.budget.accounting import bound, total
from eaief.services.retrieval.plans import Retrieval

from .gate import Requirements, applicability
from .intake import require_task, specification
from .retrieval_keys import retrieval_key
from .store import reference

Stop: TypeAlias = Literal[
    "sufficient",
    "awaiting_input",
    "deadline",
    "round_limit",
    "repeated_key",
    "budget_exhausted",
    "no_progress",
]
Results: TypeAlias = tuple[tuple[RetrievalResult, ...], ...]
PlanGap: TypeAlias = Callable[
    [RequestContext, TaskSpecification, Requirement, Gap, int], Awaitable[Sequence[RetrievalPlan]]
]


@dataclass(frozen=True)
class PlanTemplates:
    """Select configured WP-07 plans using the exact revision of each open requirement."""

    plans: Mapping[Ref, tuple[RetrievalPlan, ...]]

    async def __call__(
        self,
        ctx: RequestContext,
        spec: TaskSpecification,
        member: Requirement,
        gap: Gap,
        round_number: int,
    ) -> tuple[RetrievalPlan, ...]:
        return self.plans.get(reference(member), ())


@dataclass(frozen=True)
class RoundBudget:
    """Deployment-supplied upper bounds and measurement for the whole deduplicated round."""

    dimensions: frozenset[Dimension]
    bounds: Callable[[tuple[RetrievalPlan, ...]], tuple[BudgetQuantity, ...]]
    observe: Callable[[Results, BudgetQuantity], BudgetObservation]


@dataclass(frozen=True)
class EnrichmentOutcome:
    run: EnrichmentRun
    report: SufficiencyReport


@dataclass(frozen=True)
class OpenGap:
    member: Requirement
    gap: Gap
    hard: bool
    needs_input: bool


def child(ctx: RequestContext, operation: str, number: int = 0) -> RequestContext:
    return replace(ctx, request_id=digest([ctx.request_id, operation, number]))


def booked(receipts: Sequence[Reservation]) -> tuple[BudgetSpend, ...]:
    amounts: dict[tuple[Dimension, str, Basis], list[BudgetQuantity]] = {}
    for receipt in receipts:
        if receipt.dimension is None or receipt.unit is None or receipt.basis is None:
            raise StorageConflict("The round has an incomplete settlement receipt.")
        key = receipt.dimension, receipt.unit, receipt.basis
        value = receipt.observed
        if value is None:
            held = bound(receipt)
            value = format(held, "f") if receipt.dimension == "cost" else int(held)
        amounts.setdefault(key, []).append(
            BudgetQuantity(dimension=receipt.dimension, unit=receipt.unit, value=value)
        )
    result = []
    for (dimension, unit, basis), entries in sorted(amounts.items()):
        amount = total(*(q.decimal() for q in entries))
        result.append(
            BudgetSpend(
                basis=basis,
                booked=BudgetQuantity(
                    dimension=dimension,
                    unit=unit,
                    value=format(amount, "f") if dimension == "cost" else int(amount),
                ),
            )
        )
    return tuple(result)


async def open_gaps(
    unit: SecurityUnit, spec: TaskSpecification, report: SufficiencyReport
) -> list[OpenGap]:
    requirements = await unit.repository(Requirement)
    gaps = await unit.repository(Gap)
    open_members = [
        (await requirements.get(a.requirement), await gaps.get(a.gap), a.hard)
        for a in report.assessments
        if a.gap is not None
    ]
    ambiguous_fields = {a.field for a in spec.ambiguities}
    awaiting_keys = {
        field
        for member, gap, hard in open_members
        if hard and gap.reason == "unknown" and member.selector and member.selector.entity_mapping
        for field in member.selector.subject_fields
        if field in ambiguous_fields
    }
    result = []
    for member, gap, hard in open_members:
        waits_on_key = bool(
            gap.reason == "unknown"
            and member.selector
            and (
                ambiguous_fields if member.selector.entity_mapping else awaiting_keys
            ).intersection(member.selector.subject_fields)
        )
        result.append(
            OpenGap(member, gap, hard, applicability(member, spec) is None or waits_on_key)
        )
    return result


async def _holder(unit: SecurityUnit, ctx: RequestContext, task: Ref, lease: Lease) -> None:
    await require_lease(unit, lease)
    position = await (await unit.repository(WorkflowRun)).get(
        await (await workflow_data(unit)).head(lease.resource)
    )
    if (
        position.task.id != task.id
        or position.principal != ctx.principal
        or position.tenant != ctx.tenant
    ):
        raise StorageConflict("The worker is not bound to this task.")


@dataclass(frozen=True)
class _Round:
    """Bind the exact results to their charge. Journal references, never search content."""

    request: str
    number: int
    lease: Lease
    ctx: RequestContext
    task: Ref
    keys: tuple[str, ...]
    plans: tuple[RetrievalPlan, ...]

    @property
    def key(self) -> str:
        return digest([self.request, self.number])

    async def save(
        self, unit: SecurityUnit, groups: Results, receipts: tuple[Reservation, ...]
    ) -> None:
        await _holder(unit, self.ctx, self.task, self.lease)
        state = await unit.security()
        head = await state.get("enrichment-request", self.request)
        if (
            head is None
            or head.unpack().get("completed") != self.number
            or await state.get("enrichment-round", self.key)
        ):
            raise StorageConflict("Another worker published the round.")
        await state.put(
            "enrichment-round",
            self.key,
            JsonObject(
                {
                    "keys": list(self.keys),
                    "plans": [
                        asdict(Ref("retrieval_plan", p.id, p.revision, p.tenant))
                        for p in self.plans
                    ],
                    "results": [[asdict(reference(row)) for row in group] for group in groups],
                    "receipts": [asdict(reference(row)) for row in receipts],
                }
            ),
        )
        await state.put(
            "enrichment-request",
            self.request,
            JsonObject(head.unpack() | {"completed": self.number + 1}),
        )

    async def restore(
        self, unit: SecurityUnit
    ) -> tuple[tuple[RetrievalPlan, ...], Results, tuple[Reservation, ...]]:
        await _holder(unit, self.ctx, self.task, self.lease)
        saved = await (await unit.security()).get("enrichment-round", self.key)
        if saved is None or saved.unpack()["keys"] != list(self.keys):
            raise SnapshotConflict("A completed retrieval round cannot be matched.")
        entry = saved.unpack()
        refs = TypeAdapter(tuple[Ref, ...])
        plans = await unit.repository(RetrievalPlan)
        results = await unit.repository(RetrievalResult)
        ledger = await unit.repository(Reservation)
        addresses = refs.validate_json(canonical_json(entry["plans"]))
        originals = tuple([await plans.get(ref) for ref in addresses])
        groups = TypeAdapter(tuple[tuple[Ref, ...], ...]).validate_json(
            canonical_json(entry["results"])
        )
        hits: list[tuple[RetrievalResult, ...]] = []
        for address, group in zip(addresses, groups, strict=True):
            rows = tuple([await results.get(hit) for hit in group])
            if any(row.plan != address or row.created_by != self.ctx.principal for row in rows):
                raise StorageConflict("This round has a different result binding.")
            hits.append(rows)
        receipts = tuple(
            [await ledger.get(ref) for ref in refs.validate_json(canonical_json(entry["receipts"]))]
        )
        return originals, tuple(hits), receipts


class Enrichment:
    """Compose the gate, a deployment's planner, the WP-07 retrieval service and the ledger."""

    def __init__(
        self,
        requirements: Requirements,
        retrieval: Retrieval,
        ledger: BudgetLedger,
        planner: PlanGap,
        budget: RoundBudget,
    ) -> None:
        self.gate = requirements
        self.retrieval = retrieval
        self.ledger = ledger
        self.planner = planner
        self.budget = budget
        if ledger.policy is not requirements.policy or retrieval.index.policy is not ledger.policy:
            raise ConfigurationError(
                "Use the same request authority for enrichment, retrieval and accounting."
            )
        if not budget.dimensions:
            raise ConfigurationError("Declare the dimensions consumed by a retrieval round.")

    async def _keys(
        self, ctx: RequestContext, command: EvaluateGate, plans: Sequence[RetrievalPlan]
    ) -> list[str]:
        async with self.gate.writes.authorised(ctx, "gate.evaluate", command.task, write=False) as (
            unit,
            _,
        ):
            return [await retrieval_key(unit, ctx, plan) for plan in plans]

    async def _execute(
        self,
        ctx: RequestContext,
        command: EvaluateGate,
        plans: tuple[RetrievalPlan, ...],
        keys: tuple[str, ...],
        deadline: datetime,
        number: int,
        journal: _Round | None = None,
    ) -> tuple[Results, tuple[Reservation, ...]] | None:
        entered = False

        async def retrieve() -> Results:
            nonlocal entered
            entered = True
            if tuple(await self._keys(ctx, command, plans)) != keys:
                raise SnapshotConflict(
                    "The selected retrieval generation changed before execution."
                )
            return tuple([await self.retrieval.execute(child(ctx, p.id), p) for p in plans])

        try:
            outcome = await self.ledger.accounted_call(
                child(ctx, "reserve", number),
                command.task,
                command.stage,
                self.budget.bounds(plans),
                deadline,
                retrieve,
                self.budget.observe,
                consumes=self.budget.dimensions,
                publish=journal.save if journal else None,
            )
        except BudgetRefused:
            if entered:
                raise
            return None
        if tuple(await self._keys(ctx, command, plans)) != keys:
            raise SnapshotConflict("The retrieval generation changed during the round.")
        return outcome

    async def run(
        self,
        ctx: RequestContext,
        command: EvaluateGate,
        *,
        round_limit: int | None,
        deadline: datetime,
        as_of: datetime | None = None,
        known_at: datetime | None = None,
        lease: Lease | None = None,
    ) -> EnrichmentOutcome:
        if type(round_limit) is not int or round_limit < 0:
            raise ConfigurationError("Supply a finite nonnegative enrichment round limit.")
        require_task(ctx, command.task)
        if command.tenant != ctx.tenant or command.created_by != ctx.principal:
            raise InvalidValue("Supply an author-bound gate command for the caller's tenant.")
        clock = self.gate.policy.clock
        start, end = clock.now(), as_utc(deadline)
        effective = as_utc(as_of or start)
        fingerprint = digest(
            [
                command.model_dump(mode="json"),
                round_limit,
                end.isoformat(),
                as_utc(as_of).isoformat() if as_of else None,
                as_utc(known_at).isoformat() if known_at else None,
            ]
        )
        completed = 0
        request = digest([ctx.principal, ctx.request_id])
        async with self.gate.writes.authorised(ctx, "gate.evaluate", command.task, write=True) as (
            unit,
            decision,
        ):
            state = await unit.security()
            saved = await state.get("enrichment-request", request)
            if lease is not None:
                await _holder(unit, ctx, command.task, lease)
            if saved and lease is not None and "run" not in saved.unpack():
                fields = saved.unpack()
                if (
                    fields.get("fingerprint") != fingerprint
                    or fields.get("owner") != lease.resource.id
                ):
                    raise StorageConflict("The enrichment belongs to another operation.")
                completed = int(str(fields["completed"]))
                start = as_utc(datetime.fromisoformat(str(fields["started"])))
                effective = as_utc(as_of or start)
                run = None
            elif saved:
                fields = saved.unpack()
                if fields.get("fingerprint") != fingerprint or not isinstance(
                    fields.get("run"), str
                ):
                    raise StorageConflict(
                        "This enrichment request has other arguments or an unfinished invocation."
                    )
                run = await (await unit.repository(EnrichmentRun)).get(
                    Ref("other_registered", str(fields["run"]), 1, ctx.tenant)
                )
                effective = as_utc(datetime.fromisoformat(str(fields["effective"])))
                replay_hits = TypeAdapter(list[tuple[Ref, tuple[Ref, ...]]]).validate_json(
                    canonical_json(fields["hits"])
                )
            else:
                run = None
                binding: dict[str, JsonValue] = {"fingerprint": fingerprint}
                if lease is not None:
                    binding.update(owner=lease.resource.id, started=start.isoformat(), completed=0)
                await state.put("enrichment-request", request, JsonObject(binding))
                await self.gate.policy.change_record(
                    unit, ctx, decision, JsonObject({"operation": "enrichment started"})
                )
        if run is not None:
            # The gate rechecks current access to the final observations on every replay.
            replay = await self.gate.evaluate(
                child(ctx, "final"),
                command,
                as_of=effective,
                known_at=known_at,
                retrieved=dict(replay_hits),
            )
            return EnrichmentOutcome(run, replay)

        rounds: list[EnrichmentRound] = []
        executed: dict[str, tuple[Ref, ...]] = {}
        hits: dict[Ref, list[Ref]] = {}
        found: set[str] = set()
        receipts: list[Reservation] = []
        report = await self.gate.evaluate(
            child(ctx, "gate"), command, as_of=effective, known_at=known_at
        )
        stop: Stop
        while True:
            async with self.gate.writes.authorised(
                child(ctx, "plan", len(rounds)), "gate.evaluate", command.task, write=False
            ) as (unit, _):
                spec = await specification(unit, command.task)
                gaps = await open_gaps(unit, spec, report)
            hard = [g for g in gaps if g.hard]
            if not hard:
                stop = "sufficient"
                break
            if all(g.needs_input for g in hard):
                stop = "awaiting_input"
                break
            if len(rounds) >= completed and clock.now() >= end:
                stop = "deadline"
                break
            if len(rounds) == round_limit:
                stop = "round_limit"
                break
            proposed: list[tuple[Ref, RetrievalPlan]] = []
            for item in gaps:
                plans = await self.planner(ctx, spec, item.member, item.gap, len(rounds))
                if not plans and not item.needs_input:
                    raise ConfigurationError(
                        "Plan at least one retrieval for each retrievable gap."
                    )
                for plan in plans:
                    if (
                        plan.task != command.task
                        or plan.tenant != ctx.tenant
                        or plan.created_by != ctx.principal
                    ):
                        raise InvalidValue(
                            "The planner must supply the caller's task and source scope."
                        )
                    proposed.append((reference(item.member), plan))
            unique: dict[str, RetrievalPlan] = {}
            targets: dict[str, set[Ref]] = {}
            keys = await self._keys(ctx, command, [p for _, p in proposed])
            for (member, plan), key in zip(proposed, keys, strict=True):
                targets.setdefault(key, set()).add(member)
                if key not in executed:
                    unique.setdefault(key, plan)
                else:
                    hits.setdefault(member, []).extend(
                        h for h in executed[key] if h not in hits.get(member, [])
                    )
            if len(rounds) >= completed and clock.now() >= end:
                stop = "deadline"
                break
            if not unique:
                stop = "repeated_key"
                break
            current = tuple(
                RetrievalPlan.model_validate_json(
                    canonical_json(
                        p.model_dump(mode="json", exclude={"digest"})
                        | {
                            "id": self.gate.policy.ids.new("rtp"),
                            "created_at": clock.now().isoformat(),
                        }
                    )
                )
                for p in unique.values()
            )
            journal = (
                _Round(request, len(rounds), lease, ctx, command.task, tuple(unique), current)
                if lease is not None
                else None
            )
            if journal and len(rounds) < completed:
                async with self.gate.writes.authorised(
                    ctx, "gate.evaluate", command.task, write=False
                ) as (unit, _):
                    current, results, charged = await journal.restore(unit)
            else:
                outcome = await self._execute(
                    ctx, command, current, tuple(unique), end, len(rounds), journal
                )
                if outcome is None:
                    stop = "budget_exhausted"
                    break
                results, charged = outcome
            receipts.extend(charged)
            before = (report.gaps, report.evidence, len(found))
            for key, group in zip(unique, results, strict=True):
                executed[key] = tuple(reference(hit) for hit in group)
                for member in targets[key]:
                    hits.setdefault(member, []).extend(executed[key])
                for hit in group:
                    if hit.outcome == "found" and (hit.object_ref or hit.evidence):
                        found.add(
                            digest(
                                [
                                    asdict(hit.source),
                                    asdict(hit.object_ref) if hit.object_ref else None,
                                    hit.locator,
                                    [asdict(ref) for ref in hit.evidence],
                                ]
                            )
                        )
            rounds.append(
                EnrichmentRound(
                    keys=tuple(unique),
                    plans=tuple(
                        Ref("retrieval_plan", p.id, p.revision, ctx.tenant) for p in current
                    ),
                )
            )
            report = await self.gate.evaluate(
                child(ctx, "gate", len(rounds)),
                command,
                as_of=effective,
                known_at=known_at,
                retrieved={k: tuple(v) for k, v in hits.items()},
            )
            if (report.gaps, report.evidence, len(found)) == before:
                stop = "no_progress"
                break

        if len(rounds) < completed:
            raise SnapshotConflict("A completed round no longer has the same inputs.")
        final = await self.gate.evaluate(
            child(ctx, "final"),
            command,
            as_of=effective,
            known_at=known_at,
            retrieved={k: tuple(v) for k, v in hits.items()},
        )
        now = clock.now()
        record = EnrichmentRun(
            id=self.gate.policy.ids.new("enr"),
            revision=1,
            tenant=ctx.tenant,
            created_at=now,
            created_by=ctx.principal,
            task=command.task,
            rounds=tuple(rounds),
            stop_reason=stop,
            elapsed_microseconds=max(0, (now - start) // timedelta(microseconds=1)),
            spend=booked(receipts),
        )
        async with self.gate.writes.authorised(ctx, "gate.evaluate", command.task, write=True) as (
            unit,
            decision,
        ):
            if lease is not None:
                await _holder(unit, ctx, command.task, lease)
                recorded = await (await unit.security()).get("enrichment-request", request)
                if recorded is None or recorded.unpack().get("completed") != len(rounds):
                    raise StorageConflict("Enrichment progress has changed.")
            await (await unit.repository(EnrichmentRun)).append(record, 0)
            saved_hits: list[JsonValue] = [
                [asdict(k), [asdict(h) for h in v]] for k, v in hits.items()
            ]
            await (await unit.security()).put(
                "enrichment-request",
                request,
                JsonObject(
                    {
                        "fingerprint": fingerprint,
                        "run": record.id,
                        "report": final.id,
                        "effective": effective.isoformat(),
                        "hits": saved_hits,
                    }
                ),
            )
            await self.gate.policy.change_record(
                unit,
                ctx,
                decision,
                JsonObject({"run": record.id, "report": final.id, "reason": stop}),
            )
        return EnrichmentOutcome(record, final)
