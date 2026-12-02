"""Tenant-bound transactional storage for policy revisions and identity bindings."""

from typing import Protocol

from eaief.model.base import JsonObject


class SecurityState(Protocol):
    """State attached to the same tenant writer as the audit log and outbox."""

    async def bundle(self, address: str) -> JsonObject:
        """Read a content-verified immutable policy or raise a storage problem."""
        ...

    async def save_bundle(self, document: JsonObject) -> str:
        """Install an immutable revision once and return its canonical address."""
        ...

    async def get(self, namespace: str, key: str) -> JsonObject | None:
        """Read a tenant-local binding or return None."""
        ...

    async def put(self, namespace: str, key: str, value: JsonObject) -> None:
        """Replace a tenant-local binding within the serialized writer transaction."""
        ...
