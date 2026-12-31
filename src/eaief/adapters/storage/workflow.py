"""Indexed, tenant-local run discovery and immutable checkpoint coordinates."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import insert, select, update

from eaief.kernel.clock import as_utc
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import Lease, StageCheckpoint, WorkflowRun

from .connection import Scope
from .coordination import FencedLeases
from .schema import revisions, workflow_indexes

work = workflow_indexes["workflow_work"]
steps = workflow_indexes["workflow_steps"]


def ticks(instant: datetime) -> int:
    return (as_utc(instant) - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)


class SQLWorkflowData:
    """Use the transaction's own tenant, writer lock and clock for every projection update."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    async def current_task(self, task: Ref) -> bool:
        with self.scope.operation():
            if task.tenant != self.scope.tenant or task.kind != "task":
                return False
            latest = await self.scope.db.scalar(
                select(revisions.c.revision)
                .filter_by(tenant=task.tenant, model="Task", identifier=task.id)
                .order_by(revisions.c.revision.desc())
                .limit(1)
            )
            return bool(latest == task.revision)

    async def head(self, run: Ref) -> Ref:
        if run.tenant != self.scope.tenant or run.kind != "other_registered" or run.revision != 1:
            raise MissingRecord("Workflow unavailable.")
        with self.scope.operation():
            revision = await self.scope.db.scalar(
                select(work.c.revision).filter_by(tenant=self.scope.tenant, run=run.id)
            )
            if revision is None:
                raise MissingRecord("Workflow unavailable.")
            return Ref(run.kind, run.id, revision, run.tenant)

    async def track(self, run: WorkflowRun, due: datetime | None) -> None:
        with self.scope.operation(write=True):
            if run.tenant != self.scope.tenant or run.task.tenant != self.scope.tenant:
                raise InvalidValue("A workflow must belong to its task's tenant.")
            key = dict(tenant=self.scope.tenant, run=run.id, task=run.task.id)
            values = dict(revision=run.revision, due=ticks(due) if due is not None else None)
            if run.revision == 1:
                await self.scope.db.execute(insert(work).values(**key, **values))
            else:
                result = await self.scope.db.execute(
                    update(work).filter_by(**key, revision=run.revision - 1).values(**values)
                )
                if result.rowcount != 1:
                    raise StorageConflict("Workflow head changed.")

    async def leased_until(self, run: Ref, expiry: datetime) -> None:
        """Do not let a live lease hide later eligible work at the front of a bounded page."""
        if run.tenant != self.scope.tenant or run.revision != 1:
            raise StorageConflict("Invalid workflow lease anchor.")
        with self.scope.operation(write=True):
            result = await self.scope.db.execute(
                update(work)
                .filter_by(tenant=self.scope.tenant, run=run.id)
                .where(work.c.due.is_not(None))
                .values(due=ticks(expiry))
            )
            if result.rowcount != 1:
                raise StorageConflict("The run has ended.")

    async def due(self, now: datetime, limit: int) -> tuple[Ref, ...]:
        if type(limit) is not int or limit < 1:
            raise InvalidValue("A recovery page needs a positive size.")
        with self.scope.operation():
            query = (
                select(work.c.run)
                .filter_by(tenant=self.scope.tenant)
                .where(work.c.due <= ticks(now))
                .order_by(work.c.due, work.c.run)
                .limit(limit)
            )
            return tuple(
                Ref("other_registered", identifier, 1, self.scope.tenant)
                for identifier in await self.scope.db.scalars(query)
            )

    async def checkpoint(self, step: StageCheckpoint) -> None:
        with self.scope.operation(write=True):
            if step.tenant != self.scope.tenant or step.run.tenant != self.scope.tenant:
                raise InvalidValue("A checkpoint must belong to its run's tenant.")
            await self.scope.db.execute(
                insert(steps).values(
                    tenant=self.scope.tenant,
                    run=step.run.id,
                    sequence=step.sequence,
                    stage=step.stage,
                    iteration=step.iteration,
                    attempt=step.attempt,
                    checkpoint=step.id,
                )
            )

    async def steps(self, run: Ref, stage: str) -> tuple[Ref, ...]:
        """The checkpoints this stage wrote for the run, in order, whatever their iterations."""
        if run.tenant != self.scope.tenant or run.kind != "other_registered":
            raise MissingRecord("Workflow unavailable.")
        with self.scope.operation():
            query = (
                select(steps.c.checkpoint)
                .filter_by(tenant=self.scope.tenant, run=run.id, stage=stage)
                .order_by(steps.c.sequence)
            )
            return tuple(
                Ref("other_registered", identifier, 1, self.scope.tenant)
                for identifier in await self.scope.db.scalars(query)
            )

    async def withdraw(self, run: Ref) -> None:
        """Revoke a live worker in the same transaction as an authorised cancellation."""
        leases = FencedLeases(self.scope)
        with self.scope.operation(write=True):
            current = await leases.current(run)
        if current is not None:
            await leases.release(current)

    async def renew(self, lease: Lease, seconds: int) -> Lease:
        return await FencedLeases(self.scope).renew(lease, seconds)
