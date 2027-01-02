"""Async unit-of-work contracts shared by transactional storage adapters."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Protocol, TypeVar, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.refs import Ref
from eaief.model.base import Revision
from eaief.model.commands import Command
from eaief.model.events import Event
from eaief.model.governance import AuditRecord, PolicyDecision
from eaief.model.port_types import IdempotencyEntry, Lease

from .security import SecurityState

Record = TypeVar("Record", bound=Revision)


@runtime_checkable
class BulkReader(Protocol[Record]):
    """Optional exact-revision prefetch within the repository's transaction."""

    async def get_many(self, refs: tuple[Ref, ...]) -> dict[Ref, Record]:
        """Return visible, decodable hits only. Resolve omitted keys with get at use."""
        ...


class Repository(Protocol[Record]):
    """Tenant-filtered revision history within its owning transaction."""

    async def get(self, ref: Ref) -> Record:
        """Read the exact visible revision or raise a kernel problem if unavailable."""
        ...

    async def append(self, record: Record, expected_revision: int) -> None:
        """Append after a matching revision or raise a conflict without writing."""
        ...

    async def list(self) -> tuple[Record, ...]:
        """Read the latest visible revision of each aggregate, ordered by ID."""
        ...

    async def count(self) -> int:
        """Count distinct visible aggregate identities."""
        ...

    async def history(self, identifier: str) -> tuple[Record, ...]:
        """Read the visible revisions of one aggregate in revision order."""
        ...


@dataclass(frozen=True)
class OutboxClaim:
    """Identify one event and its fenced delivery rights in this tenant."""

    event_id: str
    sequence: int
    lease: Lease


class Outbox(Protocol):
    """Transaction-local outgoing events."""

    async def append(self, event: Event) -> None:
        """Stage a catalogued event atomically with the change, or fail the unit of work."""
        ...

    async def claim(self, holder: str, ttl_seconds: int) -> OutboxClaim | None:
        """Lease the first pending event of an available stream, or return None."""
        ...

    async def read(self, claim: OutboxClaim) -> Event:
        """Read the current event after validating its content, sequence and live fence."""
        ...

    async def acknowledge(self, claim: OutboxClaim) -> None:
        """Record delivery for the fenced head and release its lease, or conflict."""
        ...


class Idempotency(Protocol):
    """Transaction-local request fingerprint and response bindings."""

    async def lookup(self, key: str) -> IdempotencyEntry | None:
        """Return an existing binding, None for a miss, or raise on storage failure."""
        ...

    async def bind(self, entry: IdempotencyEntry) -> None:
        """Bind a response or fail on a conflicting request fingerprint."""
        ...

    async def execute(self, command: Command, effect: Callable[[], Awaitable[Ref]]) -> Ref:
        """Run an effect in this transaction once, replay its response, or reject a conflict."""
        ...


class Leases(Protocol):
    """Transaction-local, fenced ownership of work."""

    async def acquire(self, resource: Ref, holder: str, ttl_seconds: int) -> Lease:
        """Issue a fresh fence or fail on competing ownership or invalid duration."""
        ...

    async def release(self, lease: Lease) -> None:
        """Release the matching lease or fail on a stale fence."""
        ...


class AuditLog(Protocol):
    """Ordered, hash-chained audit records in the unit of work's tenant."""

    async def head(self) -> tuple[int, str | None]:
        """Return the committed or staged sequence and chain digest, or the empty head."""
        ...

    async def append(self, record: AuditRecord) -> None:
        """Extend the current head with an intact record referencing its predecessor."""
        ...

    async def verify(self) -> int:
        """Return the verified count, or raise an integrity problem naming the first bad sequence."""
        ...


class BlobStore(Protocol):
    """Immutable byte content in an explicit tenant namespace."""

    async def put(self, context: RequestContext, content: bytes) -> str:
        """Atomically store bytes and return their qualified SHA-256 digest."""
        ...

    async def get(self, context: RequestContext, address: str) -> bytes:
        """Return verified bytes or raise a problem for an invalid or unavailable address."""
        ...


class UnitOfWork(Protocol):
    """Repositories and coordination records bound to one tenant and transaction."""

    async def repository(self, model: type[Record]) -> Repository[Record]:
        """Open the repository for an aggregate type or fail if unsupported."""
        ...

    async def outbox(self) -> Outbox:
        """Open the transaction's outbox or raise a storage problem."""
        ...

    async def idempotency(self, operation: str) -> Idempotency:
        """Open the transaction's request bindings or raise a storage problem."""
        ...

    async def leases(self) -> Leases:
        """Open the transaction's lease set or raise a storage problem."""
        ...

    async def audit(self) -> AuditLog:
        """Open the tenant audit chain within this transaction."""
        ...

    async def commit(self) -> None:
        """Commit every staged change atomically or raise a storage problem."""
        ...

    async def rollback(self) -> None:
        """Discard staged work or raise if the transaction cannot be closed."""
        ...


ModelReservationWrite = Callable[[UnitOfWork, PolicyDecision], Awaitable[None]]


@runtime_checkable
class _LeaseCheck(Protocol):
    async def require(self, lease: Lease) -> None: ...


async def require_lease(
    unit: UnitOfWork, lease: Lease, *, unsupported: str = "This operation requires fenced leases."
) -> None:
    """Verify a live store fence for operations that require one."""
    leases = await unit.leases()
    if not isinstance(leases, _LeaseCheck):
        raise ConfigurationError(unsupported)
    await leases.require(lease)


@runtime_checkable
class SecurityUnit(UnitOfWork, Protocol):
    """Extend a storage transaction with tenant policy content and security bindings."""

    def savepoint(self) -> AbstractAsyncContextManager[None]:
        """Roll back staged administration on error while retaining the outer audit writer."""
        ...

    async def security(self) -> SecurityState:
        """Open the tenant policy and identity bindings."""
        ...


class Store(Protocol):
    """Create an isolated unit of work for the explicit caller context."""

    async def begin(self, context: RequestContext, write: bool = True) -> UnitOfWork:
        """Open a tenant-bound transaction or raise a kernel storage problem."""
        ...


class SecurityStore(Store, Protocol):
    """Store capability required by policy and identity services."""

    async def begin(self, context: RequestContext, write: bool = True) -> SecurityUnit:
        """Acquire the same tenant writer for security state, revisions, audit and outbox."""
        ...


Unit = TypeVar("Unit", bound=UnitOfWork, covariant=True)


class _Transactions(Protocol[Unit]):
    async def begin(self, context: RequestContext, write: bool = True) -> Unit: ...


@asynccontextmanager
async def transaction(
    store: _Transactions[Unit], context: RequestContext, write: bool = True
) -> AsyncIterator[Unit]:
    """Commit on normal exit and roll back on failures, including cancellation."""
    unit = await store.begin(context, write)
    try:
        yield unit
    except BaseException:
        await unit.rollback()
        raise
    else:
        await unit.commit()
