"""Transaction-local admission, settlement and expiry over exact account counters."""

from datetime import datetime
from decimal import Decimal, localcontext
from typing import cast

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import BudgetRefused, InvalidValue, MissingRecord, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    Budget,
    BudgetObservation,
    BudgetQuantity,
    Event,
    ModelCallDetails,
    ModelObservation,
    Reservation,
    Revision,
    RevisionNotice,
    TokenUsage,
)
from eaief.model.budget import Basis, Dimension
from eaief.ports import SecurityUnit
from eaief.ports.budget_storage import Account, BudgetData
from eaief.services.policy import Enforcement


def total(*amounts: Decimal) -> Decimal:
    """Sum finite decimals exactly, including when the ambient context has low precision."""
    whole = max(a.adjusted() for a in amounts)
    scale = min(int(a.as_tuple().exponent) for a in amounts)
    with localcontext() as context:
        context.prec = max(1, whole - scale + 1) + len(str(len(amounts)))
        return sum(amounts, Decimal(0))


def ref(record: Revision) -> Ref:
    return Ref("other_registered", record.id, record.revision, record.tenant)


def limit(budget: Budget) -> Decimal:
    return Decimal(budget.exact_limit if budget.exact_limit is not None else budget.limit)


def measured_usage(details: ModelCallDetails | None, upper: BudgetQuantity) -> BudgetObservation:
    """Convert a WP-08 observation into the caller's dimension without inventing a measurement."""
    if details is not None:
        if upper.dimension == "cost" and details.cost.amount is not None and details.cost.currency:
            return BudgetObservation(
                basis=details.cost.basis,
                quantity=BudgetQuantity(
                    dimension="cost",
                    unit=details.cost.currency,
                    value=format(details.cost.amount, "f"),
                ),
            )
        if upper.dimension == "calls" and details.attempts:
            return BudgetObservation(
                basis="actual",
                quantity=BudgetQuantity(
                    dimension="calls", unit="calls", value=len(details.attempts)
                ),
            )
        if upper.dimension == "tokens":
            usages: tuple[TokenUsage, ...]
            if details.total_tokens is not None:
                usages = (details.total_tokens,)
            else:
                usages = (details.prompt_tokens, details.completion_tokens)
            if all(u.count is not None for u in usages):
                basis: Basis = (
                    "estimated" if any(u.basis == "estimated" for u in usages) else "actual"
                )
                return BudgetObservation(
                    basis=basis,
                    quantity=BudgetQuantity(
                        dimension="tokens",
                        unit="tokens",
                        value=sum(u.count for u in usages if u.count is not None),
                    ),
                )
    return BudgetObservation(basis="unknown")


def bound(hold: Reservation) -> Decimal:
    return Decimal(hold.exact_amount if hold.exact_amount is not None else hold.amount)


def over_limit(budget: Budget, held: Decimal, spent: Decimal) -> bool:
    return not budget.unlimited and total(held, spent) > limit(budget)


class BudgetWriter:
    """Apply all ledger effects within the caller's tenant writer. Never finish its transaction."""

    def __init__(
        self, unit: SecurityUnit, data: BudgetData, policy: Enforcement, ctx: RequestContext
    ) -> None:
        self.unit = unit
        self.data = data
        self.policy = policy
        self.ctx = ctx

    async def notice(
        self, budget: Ref, reason: str, reservation: Reservation | None = None
    ) -> None:
        now = self.policy.clock.now()
        event = Event(
            id=self.policy.ids.new("evt"),
            revision=1,
            tenant=self.ctx.tenant,
            createdat=now,
            createdby=self.ctx.principal,
            source="urn:eaief:budget",
            subject=budget.id,
            time=now,
            type="eaief.budget.changed.v1",
            data=RevisionNotice(
                kind="revision",
                record=budget,
                evidence=(ref(reservation),) if reservation else (),
                reason=reason,
            ),
        )
        await (await self.unit.outbox()).append(event)

    def validate_budget(self, budget: Budget) -> str:
        """Validate the fixed scope and the exact units of its proposed limit."""
        if (
            budget.tenant != self.ctx.tenant
            or budget.created_by != self.ctx.principal
            or budget.owner.tenant != self.ctx.tenant
        ):
            raise InvalidValue("A budget needs a local owner and an author-bound revision.")
        task = "" if budget.level == "tenant" else budget.owner.id
        if budget.level == "tenant":
            if budget.owner.id != self.ctx.tenant or budget.owner.kind != "other_registered":
                raise InvalidValue("A tenant budget must name its own tenant.")
        elif budget.owner.kind != "task":
            raise InvalidValue("A task or stage budget must name its task.")
        if (budget.stage is not None) != (budget.level == "stage"):
            raise InvalidValue("Only a stage budget takes a stage name.")
        if budget.dimension == "cost":
            if budget.exact_limit is not None and int(limit(budget)) != budget.limit:
                raise InvalidValue("Supply the exact cost and its whole currency units.")
        elif budget.exact_limit is not None:
            raise InvalidValue("An integer counter cannot take a decimal limit.")
        BudgetQuantity(
            dimension=cast(Dimension, budget.dimension),
            unit=budget.unit,
            value=format(limit(budget), "f") if budget.dimension == "cost" else budget.limit,
        )
        return task

    async def change(self, budget: Budget) -> None:
        self.validate_budget(budget)
        account = await self.data.account(budget.id)
        before = account.budget
        if (before.owner, before.level, before.stage, before.dimension, before.unit) != (
            budget.owner,
            budget.level,
            budget.stage,
            budget.dimension,
            budget.unit,
        ):
            raise InvalidValue("The owner, level, stage, dimension and unit are fixed.")
        if budget.revision != before.revision + 1:
            raise StorageConflict("Supply the next budget revision.")
        await self.data.revise(budget)
        over = over_limit(budget, account.held, account.spent)
        await self.data.update(account, account.held, account.spent, over)
        await self.notice(ref(budget), "limit revised" + (" above limit" if over else ""))

    async def configure(self, budget: Budget) -> None:
        """Create a new scope before its first covered call."""
        task = self.validate_budget(budget)
        if budget.revision != 1:
            raise InvalidValue("A new budget needs its first revision.")
        if await self.data.started(task, budget.stage or "", budget.dimension):
            raise StorageConflict(
                "Configure the limit before its scope starts consuming this dimension."
            )
        await self.data.create(budget, task, budget.stage or "")
        await self.notice(ref(budget), "configured")

    async def reserve(
        self, task: Ref, stage: str, bounds: tuple[BudgetQuantity, ...], expires_at: datetime
    ) -> tuple[Reservation, ...]:
        """Admit every dimension and configured level together, or refuse the whole call."""
        if not stage.strip() or not bounds or len({q.dimension for q in bounds}) != len(bounds):
            raise InvalidValue("Supply a stage and one upper bound per consumed dimension.")
        now = self.policy.clock.now()
        if expires_at <= now:
            raise InvalidValue("A new reservation must expire in the future.")
        for identifier in await self.data.due(now):
            await self.expire(await self.data.current(identifier))
        checked: list[tuple[BudgetQuantity, tuple[Account, ...]]] = []
        for quantity in bounds:
            if quantity.decimal() == 0:
                raise InvalidValue("A consumed dimension requires a positive pre-call upper bound.")
            accounts = await self.data.accounts(task.id, stage, quantity.dimension)
            if not accounts:
                raise BudgetRefused("unconfigured", quantity.dimension)
            for account in accounts:
                budget = account.budget
                requested = total(account.spent, account.held, quantity.decimal())
                if budget.unit != quantity.unit or (
                    not budget.unlimited and requested > limit(budget)
                ):
                    raise BudgetRefused(budget.level, quantity.dimension)
            checked.append((quantity, accounts))

        results = []
        for quantity, accounts in checked:
            refs = tuple(ref(a.budget) for a in accounts)
            reservation = Reservation(
                id=self.policy.ids.new("rsv"),
                tenant=self.ctx.tenant,
                revision=1,
                created_at=now,
                created_by=self.ctx.principal,
                budget=refs[0],
                budgets=refs,
                task=task,
                stage=stage,
                dimension=quantity.dimension,
                unit=quantity.unit,
                amount=int(quantity.decimal()),
                exact_amount=quantity.value if isinstance(quantity.value, str) else None,
                expires_at=expires_at,
                state="reserved",
            )
            await self.data.save(reservation)
            for account in accounts:
                await self.data.update(
                    account, total(account.held, quantity.decimal()), account.spent, False
                )
                await self.notice(ref(account.budget), "reserved", reservation)
            results.append(reservation)
        return tuple(results)

    def revise(self, item: Reservation, **changes: object) -> Reservation:
        return Reservation.model_validate(
            {name: getattr(item, name) for name in Reservation.model_fields if name != "digest"}
            | changes
            | {
                "revision": item.revision + 1,
                "created_at": self.policy.clock.now(),
                "created_by": self.ctx.principal,
            }
        )

    async def expire(self, hold: Reservation) -> Reservation:
        """Release an open, due reservation once; preserve its identity for late spend."""
        if hold.state != "reserved" or self.policy.clock.now() < hold.expires_at:
            return hold
        booked = await (await self.unit.idempotency("budget.model")).lookup(hold.id)
        if booked is not None:
            if booked.fingerprint != hold.digest or not hold.dimension or not hold.unit:
                raise StorageConflict("The model booking does not match the reservation.")
            rows = await (await self.unit.repository(ModelObservation)).history(booked.result.id)
            if not rows or rows[0].revision != booked.result.revision:
                raise StorageConflict("The booked observation is missing.")
            details = rows[-1].call
            multiple = await (await self.unit.idempotency("budget.multiple")).lookup(hold.id)
            usage = BudgetObservation(basis="unknown")
            if multiple is None and details is not None and details.state != "incomplete":
                upper = BudgetQuantity(
                    dimension=hold.dimension, unit=hold.unit, value=hold.exact_amount or hold.amount
                )
                usage = measured_usage(details, upper)
            return await self.settle(hold, usage)
        return await self._expire_unused(hold)

    async def _expire_unused(self, hold: Reservation) -> Reservation:
        if hold.state != "reserved" or self.policy.clock.now() < hold.expires_at:
            return hold
        expired = self.revise(hold, state="expired")
        await self.data.save(expired)
        for budget in hold.budgets:
            account = await self.data.account(budget.id)
            held = total(account.held, bound(hold).copy_negate())
            await self.data.update(
                account, held, account.spent, over_limit(account.budget, held, account.spent)
            )
            await self.notice(ref(account.budget), "expired", expired)
        return expired

    async def owned(self, task: Ref, identifier: str) -> Reservation:
        hold = await self.data.current(identifier)
        if hold.task is None or hold.task.id != task.id or hold.task.tenant != task.tenant:
            raise MissingRecord("The reservation is unavailable.")
        return hold

    async def settle(self, hold: Reservation, usage: BudgetObservation) -> Reservation:
        """Book observed usage, including unknown or late usage, without releasing twice."""
        quantity = usage.quantity
        if quantity and (quantity.dimension != hold.dimension or quantity.unit != hold.unit):
            raise InvalidValue("The observation must use the reserved dimension and unit.")
        observed = quantity.value if quantity else None
        charge = quantity.decimal() if quantity else bound(hold)
        if hold.state == "settled":
            if hold.basis != usage.basis or (
                hold.observed is not None and Decimal(hold.observed) != charge
            ):
                raise StorageConflict("A different observation is already settled.")
            return hold
        hold = await self._expire_unused(hold)
        late = hold.state == "expired"
        release = Decimal(0) if late else bound(hold)
        updates = []
        for budget in hold.budgets:
            account = await self.data.account(budget.id)
            held = total(account.held, release.copy_negate())
            spent = total(account.spent, charge)
            over = over_limit(account.budget, held, spent)
            updates.append((account, held, spent, over))
        settled = self.revise(
            hold,
            state="settled",
            observed=observed,
            basis=usage.basis,
            late=late,
            overrun=charge > bound(hold),
        )
        await self.data.save(settled)
        for account, held, spent, over in updates:
            await self.data.update(account, held, spent, over)
            reason = "late settled" if late else "settled"
            if settled.overrun:
                reason += f", reservation exceeded {bound(hold):f} {hold.unit}"
            if over:
                reason += ", budget over limit"
            await self.notice(ref(account.budget), reason, settled)
        return settled
