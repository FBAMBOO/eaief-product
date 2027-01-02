"""SQLAlchemy Core implementation of the transactional storage ports."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
from sqlalchemy.ext.asyncio import AsyncEngine

from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, StorageBusy
from eaief.model import CONTRACT_MODELS, PayloadRegistry, Revision
from eaief.ports.action_storage import TargetClaimBusy
from eaief.ports.index_storage import IndexData, managed_snapshot
from eaief.ports.storage import (
    AuditLog,
    Idempotency,
    Leases,
    Outbox,
    Record,
    Repository,
    SecurityStore,
    SecurityUnit,
    transaction,
)
from eaief.ports.storage_timing import current_timing

from . import sqlite
from .action_claims import target_claim
from .actions import SQLActionData
from .audit import AuditChain
from .budget import SQLBudgetData
from .catalogue import SQLCatalogueData, reserve_sqlite_snapshot
from .connection import (
    DISPOSE_MARGIN_SECONDS,
    Scope,
    connection_errors,
    disposal_bound,
    dispose_engine,
)
from .context import SQLContextData
from .coordination import FencedLeases, RequestBindings
from .delivery import SQLDeliveryData
from .knowledge import SQLKnowledgeData
from .outbox import EventQueue
from .records import RevisionRepository
from .registry import SQLInitialTypes
from .security import SQLSecurity
from .sources import SQLBlobStore, SQLSourceData
from .workflow import SQLWorkflowData


class SQLUnit(SecurityUnit):
    """Bind every repository and coordination port to one connection and explicit tenant."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    async def repository(self, model: type[Record]) -> Repository[Record]:
        if model not in CONTRACT_MODELS or not issubclass(model, Revision):
            raise InvalidValue("Choose a registered aggregate type.")
        return RevisionRepository(self.scope, model)

    async def outbox(self) -> Outbox:
        return EventQueue(self.scope)

    async def idempotency(self, operation: str) -> Idempotency:
        return RequestBindings(self.scope, operation)

    async def knowledge_data(self) -> SQLKnowledgeData:
        return SQLKnowledgeData(self.scope)

    async def workflow_data(self) -> SQLWorkflowData:
        return SQLWorkflowData(self.scope)

    async def leases(self) -> Leases:
        return FencedLeases(self.scope)

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        with self.scope.operation(write=True):
            nested = await self.scope.db.begin_nested()
        try:
            yield
        except BaseException:
            with anyio.CancelScope(shield=True):
                async with connection_errors():
                    await nested.rollback()
            raise
        else:
            async with connection_errors():
                await nested.commit()

    async def security(self) -> SQLSecurity:
        return SQLSecurity(self.scope)

    async def initial_types(self) -> SQLInitialTypes:
        return SQLInitialTypes(self.scope)

    async def source_data(self) -> SQLSourceData:
        return SQLSourceData(self.scope)

    async def index_data(self) -> IndexData:
        from ..index import LexicalProjection

        return LexicalProjection(self.scope)

    async def action_data(self) -> SQLActionData:
        return SQLActionData(self.scope)

    async def delivery_data(self) -> SQLDeliveryData:
        return SQLDeliveryData(self.scope)

    async def context_data(self) -> SQLContextData:
        return SQLContextData(self.scope)

    async def budget_data(self) -> SQLBudgetData:
        return SQLBudgetData(self.scope)

    async def catalogue_data(self) -> SQLCatalogueData:
        return SQLCatalogueData(self.scope)

    async def audit(self) -> AuditLog:
        return AuditChain(self.scope)

    async def commit(self) -> None:
        await self.scope.finish(True)

    async def rollback(self) -> None:
        await self.scope.finish(False)


class SQLStore(SecurityStore):
    """Open explicit tenant transactions on a migrated SQLite or PostgreSQL engine."""

    def __init__(
        self,
        engine: AsyncEngine,
        clock: Clock,
        *,
        timeout_ms: int = 5000,
        claim_capacity: int = 15,
        registry: PayloadRegistry | None = None,
        dispose_seconds: float | None = None,
    ) -> None:
        # A shorter explicit bound is safe. Without one, outlast the store's own writer wait.
        self.dispose_seconds = disposal_bound(
            timeout_ms / 1000 + DISPOSE_MARGIN_SECONDS
            if dispose_seconds is None
            else dispose_seconds
        )
        self.blobs = SQLBlobStore(self)
        self.engine = engine
        self.clock = clock
        self.timeout_ms = timeout_ms
        self.registry = registry
        self._sqlite_writer_turn = anyio.Lock()
        # Bound the detached PostgreSQL sessions independently of transaction checkouts.
        self._claim_slots = anyio.Semaphore(claim_capacity)

    async def dispose(self) -> None:
        """Close the store's engine within dispose_seconds or raise StorageError."""
        async with connection_errors():
            await dispose_engine(self.engine, self.dispose_seconds)

    @asynccontextmanager
    async def target_claim(self, key: str) -> AsyncIterator[None]:
        postgres = self.engine.dialect.name == "postgresql"
        if postgres:
            try:
                self._claim_slots.acquire_nowait()
            except anyio.WouldBlock:
                raise TargetClaimBusy("The target claim capacity is in use.") from None
        try:
            async with target_claim(self.engine, key):
                yield
        finally:
            if postgres:
                self._claim_slots.release()

    @asynccontextmanager
    async def catalogue_snapshot(self, ctx: RequestContext) -> AsyncIterator[SQLUnit]:
        """Acquire one stable, read-only catalogue view within the caller's operation budget."""
        if self.engine.dialect.name != "sqlite":
            async with transaction(self, ctx, write=False) as unit:
                yield unit
            return
        async with connection_errors(), self.engine.begin() as connection:
            await reserve_sqlite_snapshot(connection, self.timeout_ms)
            scope = Scope(connection, ctx, self.clock, False, self.registry)
            try:
                yield SQLUnit(scope)
            finally:
                scope.closed = True

    @asynccontextmanager
    async def retrieval_snapshot(self, ctx: RequestContext) -> AsyncIterator[SecurityUnit]:
        """Use WAL or repeatable read for native plan reads without a tenant writer lock."""
        unit = await self._begin(ctx, write=False, snapshot=True)
        async with managed_snapshot(unit) as snapshot:
            yield snapshot

    def supports_workflow(self) -> bool:
        """Provide tenant-local workflow scheduling and fenced lease renewal."""
        return True

    def supports_due_pages(self) -> bool:
        """The transaction's workflow projection provides ordered continuation reads."""
        return callable(getattr(SQLWorkflowData, "due_page", None))

    async def begin(self, context: RequestContext, write: bool = True) -> SQLUnit:
        """Acquire a tenant-bound connection and writer lock, or raise a redacted problem."""
        return await self._begin(context, write=write, snapshot=False)

    async def _begin(self, context: RequestContext, *, write: bool, snapshot: bool) -> SQLUnit:
        async with connection_errors():
            timing = current_timing() if not write else None
            connection = await self.engine.connect()
            try:
                if timing is not None and timing.phase == "reader_checkout":
                    timing.enter("reader_begin")
                if self.engine.dialect.name == "postgresql":
                    from .postgres import bind_context

                    await bind_context(connection, context.tenant, write, snapshot=snapshot)
                elif write:
                    # SQLite's busy handler backs off independently on each connection.
                    # Queue local contenders only until BEGIN IMMEDIATE has succeeded.
                    with anyio.move_on_after(self.timeout_ms / 1000) as wait:
                        async with self._sqlite_writer_turn:
                            await sqlite.bind_context(connection, True, self.timeout_ms)
                    if wait.cancel_called:
                        raise StorageBusy("The writer wait expired. Retry the transaction.")
                else:
                    await sqlite.bind_context(connection, write, self.timeout_ms)
                if timing is not None and timing.phase == "reader_begin":
                    timing.enter("reader_fetch")
            except BaseException:
                with anyio.CancelScope(shield=True):
                    await connection.close()
                raise
        return SQLUnit(Scope(connection, context, self.clock, write, self.registry))
