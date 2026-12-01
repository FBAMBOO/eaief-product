"""Async unit-of-work contracts shared by transactional storage adapters."""

from typing import Protocol, TypeVar

from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model.base import Revision
from eaief.model.events import Event
from eaief.model.port_types import IdempotencyEntry, Lease

Record = TypeVar("Record", bound=Revision)


class Repository(Protocol[Record]):
    """Tenant-filtered revision history within its owning transaction."""

    async def get(self, ref: Ref) -> Record:
        """Read the exact visible revision or raise a kernel problem if unavailable."""
        ...

    async def append(self, record: Record, expected_revision: int) -> None:
        """Append after a matching revision or raise a conflict without writing."""
        ...


class Outbox(Protocol):
    """Transaction-local outgoing events."""

    async def append(self, event: Event) -> None:
        """Stage a catalogued event atomically with the change, or fail the unit of work."""
        ...


class Idempotency(Protocol):
    """Transaction-local request fingerprint and response bindings."""

    async def lookup(self, key: str) -> IdempotencyEntry | None:
        """Return an existing binding, None for a miss, or raise on storage failure."""
        ...

    async def bind(self, entry: IdempotencyEntry) -> None:
        """Bind a response or fail on a conflicting request fingerprint."""
        ...


class Leases(Protocol):
    """Transaction-local, fenced ownership of work."""

    async def acquire(self, resource: Ref, holder: str, ttl_seconds: int) -> Lease:
        """Issue a fresh fence or fail on competing ownership or invalid duration."""
        ...

    async def release(self, lease: Lease) -> None:
        """Release the matching lease or fail on a stale fence."""
        ...


class UnitOfWork(Protocol):
    """Repositories and coordination records bound to one tenant and transaction."""

    async def repository(self, model: type[Record]) -> Repository[Record]:
        """Open the repository for an aggregate type or fail if unsupported."""
        ...

    async def outbox(self) -> Outbox:
        """Open the transaction's outbox or raise a storage problem."""
        ...

    async def idempotency(self) -> Idempotency:
        """Open the transaction's request bindings or raise a storage problem."""
        ...

    async def leases(self) -> Leases:
        """Open the transaction's lease set or raise a storage problem."""
        ...

    async def commit(self) -> None:
        """Commit every staged change atomically or raise a storage problem."""
        ...

    async def rollback(self) -> None:
        """Discard staged work or raise if the transaction cannot be closed."""
        ...


class Store(Protocol):
    """Create an isolated unit of work for the explicit caller context."""

    async def begin(self, context: RequestContext) -> UnitOfWork:
        """Open a tenant-bound transaction or raise a kernel storage problem."""
        ...
