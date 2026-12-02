"""Tenant-local indexes for source configuration, capture, ingestion and type registration."""

from typing import Literal, Protocol, runtime_checkable

from eaief.kernel.errors import ConfigurationError
from eaief.model import JsonObject

from .storage import UnitOfWork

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
