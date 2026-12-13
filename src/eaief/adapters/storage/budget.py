"""Exact balance and expiry projections inside SQLStore's tenant writer."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import RowMapping, and_, insert, or_, select, update

from eaief.kernel.errors import MissingRecord, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import Budget, Reservation
from eaief.ports.budget_storage import Account, BudgetData
from eaief.ports.catalogue_storage import micros

from .connection import Scope
from .records import RevisionRepository
from .schema import budget_indexes, revisions

accounts = budget_indexes["budget_accounts"]
reservations = budget_indexes["budget_reservations"]


class SQLBudgetData(BudgetData):
    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.budgets = RevisionRepository(scope, Budget)
        self.reservations = RevisionRepository(scope, Reservation)

    async def create(self, budget: Budget, task: str, stage: str) -> None:
        with self.scope.operation(write=True):
            await self.budgets.append(budget, 0)
            await self.scope.db.execute(
                insert(accounts).values(
                    tenant=self.scope.tenant,
                    identifier=budget.id,
                    task=task,
                    stage=stage,
                    dimension=budget.dimension,
                    held="0",
                    spent="0",
                    overrun=False,
                    version=1,
                )
            )

    async def revise(self, budget: Budget) -> None:
        await self.budgets.append(budget, budget.revision - 1)

    async def _account(self, row: RowMapping) -> Account:
        head = await self.scope.db.scalar(
            select(revisions.c.revision)
            .where(self.budgets.filter, revisions.c.identifier == row["identifier"])
            .order_by(revisions.c.revision.desc())
            .limit(1)
        )
        if head is None:
            raise MissingRecord("The budget is unavailable.")
        budget = await self.budgets.get(
            Ref("other_registered", row["identifier"], head, self.scope.tenant)
        )
        return Account(
            budget, Decimal(row["held"]), Decimal(row["spent"]), row["overrun"], row["version"]
        )

    async def started(self, task: str, stage: str, dimension: str) -> bool:
        with self.scope.operation():
            query = select(reservations.c.identifier).where(
                reservations.c.tenant == self.scope.tenant,
                reservations.c.dimension == dimension,
            )
            if task:
                query = query.where(reservations.c.task == task)
            if stage:
                query = query.where(reservations.c.stage == stage)
            return await self.scope.db.scalar(query.limit(1)) is not None

    async def accounts(self, task: str, stage: str, dimension: str) -> tuple[Account, ...]:
        with self.scope.operation():
            rows = (
                (
                    await self.scope.db.execute(
                        select(accounts)
                        .where(
                            accounts.c.tenant == self.scope.tenant,
                            accounts.c.dimension == dimension,
                            or_(
                                accounts.c.task == "",
                                and_(accounts.c.task == task, accounts.c.stage.in_(("", stage))),
                            ),
                        )
                        .order_by(accounts.c.task.desc(), accounts.c.stage.desc())
                    )
                )
                .mappings()
                .all()
            )
            return tuple([await self._account(row) for row in rows])

    async def account(self, identifier: str) -> Account:
        with self.scope.operation():
            row = (
                (
                    await self.scope.db.execute(
                        select(accounts).where(
                            accounts.c.tenant == self.scope.tenant,
                            accounts.c.identifier == identifier,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise MissingRecord("The budget is unavailable.")
            return await self._account(row)

    async def update(self, before: Account, held: Decimal, spent: Decimal, overrun: bool) -> None:
        with self.scope.operation(write=True):
            changed = await self.scope.db.execute(
                update(accounts)
                .where(
                    accounts.c.tenant == self.scope.tenant,
                    accounts.c.identifier == before.budget.id,
                    accounts.c.version == before.version,
                )
                .values(
                    held=str(held), spent=str(spent), overrun=overrun, version=before.version + 1
                )
            )
            if changed.rowcount != 1:
                raise StorageConflict("The budget balance changed before publication.")

    async def current(self, identifier: str) -> Reservation:
        with self.scope.operation():
            revision = await self.scope.db.scalar(
                select(reservations.c.revision).where(
                    reservations.c.tenant == self.scope.tenant,
                    reservations.c.identifier == identifier,
                )
            )
            if revision is None:
                raise MissingRecord("The reservation is unavailable.")
            return await self.reservations.get(
                Ref("other_registered", identifier, revision, self.scope.tenant)
            )

    async def save(self, reservation: Reservation) -> None:
        with self.scope.operation(write=True):
            await self.reservations.append(reservation, reservation.revision - 1)
            identity = dict(tenant=self.scope.tenant, identifier=reservation.id)
            values = dict(
                revision=reservation.revision,
                state=reservation.state,
                expires_at=micros(reservation.expires_at),
            )
            if reservation.revision == 1:
                await self.scope.db.execute(
                    insert(reservations).values(
                        **identity,
                        **values,
                        task=reservation.task.id if reservation.task else None,
                        stage=reservation.stage,
                        dimension=reservation.dimension,
                    )
                )
                return
            changed = await self.scope.db.execute(
                update(reservations)
                .where(
                    reservations.c.tenant == self.scope.tenant,
                    reservations.c.identifier == reservation.id,
                    reservations.c.revision == reservation.revision - 1,
                )
                .values(**values)
            )
            if changed.rowcount != 1:
                raise StorageConflict("The reservation changed before publication.")

    async def due(self, now: datetime, *, limit: int | None = None) -> tuple[str, ...]:
        with self.scope.operation():
            ids = await self.scope.db.scalars(
                select(reservations.c.identifier)
                .where(
                    reservations.c.tenant == self.scope.tenant,
                    reservations.c.state == "reserved",
                    reservations.c.expires_at <= micros(now),
                )
                .order_by(reservations.c.expires_at, reservations.c.identifier)
                .limit(limit)
            )
            return tuple(ids)
