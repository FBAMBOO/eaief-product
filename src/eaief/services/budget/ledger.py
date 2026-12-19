"""Policy-bound public operations on a tenant's durable budget ledger."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from typing import TypeVar

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.clock import as_utc
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    BudgetRefused,
    InvalidValue,
    SnapshotConflict,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.ids import parse_id
from eaief.kernel.refs import Ref
from eaief.model import (
    Budget,
    BudgetObservation,
    BudgetQuantity,
    JsonObject,
    PolicyDecision,
    Reservation,
)
from eaief.model.budget import Dimension
from eaief.ports import SecurityUnit, UnitOfWork, transaction
from eaief.ports.budget_storage import Account, budget_data
from eaief.ports.context_call import ContextBudgetAdmission, model_booking
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import authority

from .accounting import BudgetWriter, over_limit, ref

Result = TypeVar("Result")
Effect = Callable[[BudgetWriter], Awaitable[tuple[Reservation, ...]]]


class BudgetLedger:
    """Authorize operations, bind request results, and commit before an external call starts."""

    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    @staticmethod
    def _task(ctx: RequestContext, task: Ref) -> None:
        if task.kind != "task" or task.tenant != ctx.tenant:
            raise InvalidValue("Supply the caller's task reference.")

    async def _verify(
        self, unit: SecurityUnit, ctx: RequestContext, decision: PolicyDecision
    ) -> None:
        snapshot = await authority(unit, ctx)
        binding = await (await unit.security()).get("identity-decision", decision.id)
        if (
            snapshot.address != decision.policy_epoch
            or snapshot.caller is None
            or binding is None
            or binding.unpack().get("binding") != snapshot.binding
        ):
            raise SnapshotConflict("Budget authority changed before the ledger operation.")

    async def _change(
        self, ctx: RequestContext, action: str, target: Ref, arguments: JsonObject, effect: Effect
    ) -> tuple[tuple[Reservation, ...], bool]:
        decision = await self.policy.enforce(ctx, action, target, attributes=arguments)
        async with transaction(self.policy.store, ctx) as unit:
            value, fresh = await self._write_change(unit, ctx, decision, arguments, effect)
        return self._receipts(value), fresh

    async def _write_change(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        decision: PolicyDecision,
        arguments: JsonObject,
        effect: Effect,
    ) -> tuple[JsonObject, bool]:
        action, target = decision.action, decision.resource
        fingerprint = digest(
            {
                "action": action,
                "target": target.id,
                "revision": target.revision,
                "arguments": arguments.unpack(),
            }
        )
        key = digest({"actor": ctx.principal, "request": ctx.request_id})
        state = await unit.security()
        await self._verify(unit, ctx, decision)
        prior = await state.get("budget-request", key)
        if prior is not None:
            value = prior.unpack()
            if value.get("fingerprint") != fingerprint:
                raise StorageConflict("This request is bound to different budget arguments.")
        else:
            writer = BudgetWriter(unit, await budget_data(unit), self.policy, ctx)
            try:
                records = await effect(writer)
            except BudgetRefused as refusal:
                # Expiries discovered in this writer still take effect. Admission checks
                # every dimension before staging a new hold.
                value = {
                    "fingerprint": fingerprint,
                    "level": refusal.level,
                    "dimension": refusal.dimension,
                }
            else:
                value = {
                    "fingerprint": fingerprint,
                    "records": [r.model_dump(mode="json") for r in records],
                }
            await state.put("budget-request", key, JsonObject(value))
            await self.policy.change_record(
                unit,
                ctx,
                decision,
                JsonObject(
                    {
                        "operation": action,
                        "outcome": "refused" if "level" in value else "applied",
                        "request_fingerprint": fingerprint,
                    }
                ),
            )
        return JsonObject(value), prior is None

    @staticmethod
    def _receipts(record: JsonObject) -> tuple[Reservation, ...]:
        value = record.unpack()
        if isinstance(value.get("level"), str):
            raise BudgetRefused(str(value["level"]), str(value["dimension"]))
        raw = value.get("records")
        if not isinstance(raw, list):
            raise StorageIntegrity("The budget receipt is invalid.")
        return tuple(Reservation.model_validate_json(canonical_json(r)) for r in raw)

    async def configure(self, ctx: RequestContext, budget: Budget) -> None:
        """Install a limit or explicit unlimited scope before the first charge."""

        async def create(writer: BudgetWriter) -> tuple[Reservation, ...]:
            await writer.configure(budget)
            return ()

        await self._change(
            ctx,
            "budget.configure",
            budget.owner,
            JsonObject(budget.model_dump(mode="json")),
            create,
        )

    async def change(self, ctx: RequestContext, budget: Budget) -> None:
        """Append an authorised limit revision without replacing its balance or prior grants."""
        if budget.revision < 2:
            raise InvalidValue("Supply a revision of an existing budget.")

        async def revise(writer: BudgetWriter) -> tuple[Reservation, ...]:
            await writer.change(budget)
            return ()

        await self._change(
            ctx,
            "admin.budget.change",
            replace(ref(budget), revision=budget.revision - 1),
            JsonObject(budget.model_dump(mode="json")),
            revise,
        )

    async def _reserve(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        bounds: tuple[BudgetQuantity, ...],
        expires_at: datetime,
        consumes: frozenset[Dimension] = frozenset(),
    ) -> tuple[tuple[Reservation, ...], bool]:
        arguments, admit = self._admission(ctx, task, stage, bounds, expires_at, consumes)
        return await self._change(ctx, "budget.reserve", task, arguments, admit)

    def _admission(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        bounds: tuple[BudgetQuantity, ...],
        expires_at: datetime,
        consumes: frozenset[Dimension],
    ) -> tuple[JsonObject, Effect]:
        self._task(ctx, task)
        end = as_utc(expires_at)
        arguments = JsonObject(
            {
                "stage": stage,
                "bounds": [q.model_dump(mode="json") for q in bounds],
                "expires_at": end.isoformat(),
                "consumes": [dimension for dimension in sorted(consumes)],
            }
        )

        async def admit(writer: BudgetWriter) -> tuple[Reservation, ...]:
            missing = consumes.difference(q.dimension for q in bounds)
            if missing:
                raise BudgetRefused("unbounded", min(missing))
            return await writer.reserve(task, stage, bounds, end)

        return arguments, admit

    async def reserve(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        bounds: tuple[BudgetQuantity, ...],
        expires_at: datetime,
        *,
        consumes: frozenset[Dimension] = frozenset(),
    ) -> tuple[Reservation, ...]:
        """Atomically reserve all upper bounds or raise a typed, figure-free refusal."""
        records, _ = await self._reserve(ctx, task, stage, bounds, expires_at, consumes)
        return records

    async def settle(
        self, ctx: RequestContext, task: Ref, reservation: str, observation: BudgetObservation
    ) -> Reservation:
        """Book the observed usage of one logical reservation and return its terminal receipt."""
        self._task(ctx, task)

        async def apply(writer: BudgetWriter) -> tuple[Reservation, ...]:
            return (await writer.settle(await writer.owned(task, reservation), observation),)

        result, _ = await self._change(
            ctx,
            "budget.settle",
            task,
            JsonObject(
                {"reservation": reservation, "observation": observation.model_dump(mode="json")}
            ),
            apply,
        )
        return result[0]

    async def expire(self, ctx: RequestContext, task: Ref, reservation: str) -> Reservation:
        """Release an open reservation if it has reached its expiry on the injected clock."""
        self._task(ctx, task)

        async def apply(writer: BudgetWriter) -> tuple[Reservation, ...]:
            return (await writer.expire(await writer.owned(task, reservation)),)

        result, _ = await self._change(
            ctx, "budget.expire", task, JsonObject({"reservation": reservation}), apply
        )
        return result[0]

    async def sweep(self, ctx: RequestContext, tenant: Ref, limit: int) -> tuple[Reservation, ...]:
        """Classify one bounded page of due reservations in the tenant writer."""
        if (
            type(limit) is not int
            or limit <= 0
            or tenant.tenant != ctx.tenant
            or tenant.id != ctx.tenant
            or tenant.kind != "other_registered"
        ):
            raise InvalidValue("Supply the caller's tenant and a positive page size.")

        async def apply(writer: BudgetWriter) -> tuple[Reservation, ...]:
            ids = await writer.data.due(self.policy.clock.now(), limit=limit)
            return tuple([await writer.expire(await writer.data.current(key)) for key in ids])

        result, _ = await self._change(
            ctx, "budget.sweep", tenant, JsonObject({"limit": limit}), apply
        )
        return result

    async def balance(self, ctx: RequestContext, budget: Ref) -> Account:
        """Read figures only after a permit on the exact budget."""
        if budget.kind != "other_registered" or budget.tenant != ctx.tenant:
            raise InvalidValue("Supply the configured budget reference.")
        parse_id(budget.id, expected_prefix=Budget.prefix)
        decision = await self.policy.enforce(ctx, "budget.read", budget)
        async with transaction(self.policy.store, ctx, write=False) as unit:
            await self._verify(unit, ctx, decision)
            current = await (await budget_data(unit)).account(budget.id)
            return replace(current, overrun=over_limit(current.budget, current.held, current.spent))

    async def call(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        bounds: tuple[BudgetQuantity, ...],
        expires_at: datetime,
        operation: Callable[[], Awaitable[Result]],
        observed: Callable[[Result, BudgetQuantity], BudgetObservation],
        *,
        consumes: frozenset[Dimension],
    ) -> Result:
        """Commit the bounds before invoking an adapter. Incomplete calls retain expiring holds."""
        result, _ = await self.accounted_call(
            ctx, task, stage, bounds, expires_at, operation, observed, consumes=consumes
        )
        return result

    async def accounted_call(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        bounds: tuple[BudgetQuantity, ...],
        expires_at: datetime,
        operation: Callable[[], Awaitable[Result]],
        observed: Callable[[Result, BudgetQuantity], BudgetObservation],
        *,
        consumes: frozenset[Dimension],
        publish: Callable[[SecurityUnit, Result, tuple[Reservation, ...]], Awaitable[None]]
        | None = None,
    ) -> tuple[Result, tuple[Reservation, ...]]:
        """Return the durable settlement receipts together with the operation result."""
        holds, fresh = await self._reserve(ctx, task, stage, bounds, expires_at, consumes)
        if not fresh:
            raise StorageConflict(
                "This call already has a durable reservation; reconcile its receipt."
            )
        with model_booking(ctx) as booking:
            booking.holds = tuple(map(ref, holds))
            result = await operation()
        return result, await self._settle_call(ctx, task, holds, bounds, result, observed, publish)

    async def context_call(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        bounds: tuple[BudgetQuantity, ...],
        expires_at: datetime,
        operation: Callable[[ContextBudgetAdmission], Awaitable[Result]],
        observed: Callable[[Result, BudgetQuantity], BudgetObservation],
        *,
        consumes: frozenset[Dimension],
    ) -> Result:
        """Stage the budget hold in the initial model reservation's verified writer."""
        arguments, admit = self._admission(ctx, task, stage, bounds, expires_at, consumes)
        decision = await self.policy.enforce(ctx, "budget.reserve", task, attributes=arguments)
        holds: tuple[Reservation, ...] | None = None

        async def reserve(unit: UnitOfWork) -> None:
            nonlocal holds
            if not isinstance(unit, SecurityUnit):
                raise StorageIntegrity("Context budget admission requires the governed writer.")
            record, fresh = await self._write_change(unit, ctx, decision, arguments, admit)
            receipts = self._receipts(record)
            if not fresh:
                raise StorageConflict(
                    "This call already has a durable reservation; reconcile its receipt."
                )
            holds = receipts
            booking.holds = tuple(map(ref, receipts))

        with model_booking(ctx) as booking:
            result = await operation(reserve)
        if holds is None:
            raise StorageIntegrity("The context provider did not reserve its budget.")
        await self._settle_call(ctx, task, holds, bounds, result, observed)
        return result

    async def _settle_call(
        self,
        ctx: RequestContext,
        task: Ref,
        holds: tuple[Reservation, ...],
        bounds: tuple[BudgetQuantity, ...],
        result: Result,
        observed: Callable[[Result, BudgetQuantity], BudgetObservation],
        publish: Callable[[SecurityUnit, Result, tuple[Reservation, ...]], Awaitable[None]]
        | None = None,
    ) -> tuple[Reservation, ...]:
        observations = [
            (hold.id, observed(result, upper)) for hold, upper in zip(holds, bounds, strict=True)
        ]

        async def settle_call(writer: BudgetWriter) -> tuple[Reservation, ...]:
            settled = tuple(
                [
                    await writer.settle(await writer.owned(task, identifier), usage)
                    for identifier, usage in observations
                ]
            )

            if publish is not None:
                await publish(writer.unit, result, settled)
            return settled

        settlement_id = digest(
            {"call_request": ctx.request_id, "reservations": [h.id for h in holds]}
        )
        receipts, _ = await self._change(
            replace(ctx, request_id=settlement_id),
            "budget.settle",
            task,
            JsonObject(
                {
                    "observations": [
                        {"reservation": i, "usage": u.model_dump(mode="json")}
                        for i, u in observations
                    ]
                }
            ),
            settle_call,
        )
        return receipts
