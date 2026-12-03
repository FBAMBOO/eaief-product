"""Tenant-local indexes for source configuration, capture, ingestion and type registration."""

from typing import Literal, Protocol, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PayloadRegistry, TypeDefinition
from eaief.model.payloads import registered_builtins

from .storage import Repository, UnitOfWork

Collection = Literal[
    "source_settings",
    "source_views",
    "source_entries",
    "source_pages",
    "ingestion_runs",
    "ingestion_cursors",
    "object_heads",
    "source_quarantine",
    "type_versions",
    "type_migrations",
]


@runtime_checkable
class TransactionalBlobReader(Protocol):
    """Read a blob on the caller's active transaction when both belong to the same store."""

    async def get_in_unit(
        self, context: RequestContext, unit: UnitOfWork, address: str
    ) -> bytes: ...


class SourceData(Protocol):
    """Index a canonical document by collection, owner and key within the current transaction."""

    async def get(self, collection: Collection, owner: str, key: str) -> JsonObject | None:
        """Return the tenant's value, or None when absent."""
        ...

    async def put(self, collection: Collection, owner: str, key: str, value: JsonObject) -> None:
        """Write the tenant's value atomically with the rest of this transaction."""
        ...

    async def page(
        self, collection: Collection, owner: str, after: str, limit: int
    ) -> dict[str, JsonObject]:
        """Seek a bounded page of tenant-local entries in binary key order."""
        ...


@runtime_checkable
class _SourceUnit(Protocol):
    async def source_data(self) -> SourceData: ...


async def source_data(unit: UnitOfWork) -> SourceData:
    """Require the source storage capability without changing the original store protocol."""
    if not isinstance(unit, _SourceUnit):
        raise ConfigurationError("This store does not provide source storage.")
    return await unit.source_data()


async def registered_definition(
    data: SourceData, repo: Repository[TypeDefinition], tenant: str, name: str, revision: int
) -> TypeDefinition | None:
    """Resolve the exact local payload revision, checking the secondary index against its owner."""
    row = await data.get("type_versions", name, f"r/{revision}")
    if row is None:
        return None
    identifier = row.unpack().get("identifier")
    if not isinstance(identifier, str):
        raise StorageIntegrity("Invalid registered type reference.")
    definition = await repo.get(Ref("type_registration", identifier, revision, tenant))
    if definition.type_id != name:
        raise StorageIntegrity("The stored type does not match its registration.")
    return definition


async def payload_registry(
    data: SourceData, repo: Repository[TypeDefinition], tenant: str, name: str, revision: int
) -> PayloadRegistry | None:
    """Supply nonportable payload validation from the exact registered tenant definition."""
    if revision == 1 and any(n == name for n, _ in registered_builtins()):
        return None
    definition = await registered_definition(data, repo, tenant, name, revision)
    return PayloadRegistry(definition) if definition else None
