"""Immutable tenant- and source-scoped manifests, stored independently of record bytes."""

from typing import Protocol, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, Lease, Snapshot
from eaief.ports import BlobStore, SecurityStore, SecurityUnit, transaction
from eaief.ports.source_manifest import Capture, ManifestEntry, Section
from eaief.ports.source_storage import SourceData, source_data


@runtime_checkable
class _Fenced(Protocol):
    async def require(self, lease: Lease) -> None: ...


async def require_lease(unit: SecurityUnit, lease: Lease) -> None:
    leases = await unit.leases()
    if not isinstance(leases, _Fenced):
        raise ConfigurationError("Ingestion requires a store with fenced leases.")
    await leases.require(lease)


class StoredArchive:
    """Read and publish source-private captures with the current source revision fenced."""

    def __init__(self, store: SecurityStore, blobs: BlobStore, lease: Lease | None = None) -> None:
        self.store = store
        self.blobs = blobs
        self.lease = lease

    async def _active(self, unit: SecurityUnit, ref: Ref) -> SourceData:
        if self.lease is not None:
            await require_lease(unit, self.lease)
        data = await source_data(unit)
        current = await data.get("source_settings", ref.id, "current")
        if (
            not current
            or current.unpack().get("revision") != ref.revision
            or current.unpack().get("state") not in ("active", "degraded")
        ):
            raise StorageConflict("The source is no longer active at this revision.")
        return data

    async def load(self, context: RequestContext, source: Ref, key: str) -> JsonObject | None:
        if source.tenant != context.tenant:
            raise InvalidValue("The source belongs to a different tenant.")
        async with transaction(self.store, context, False) as unit:
            data = await self._active(unit, source)
            if key == "latest":
                index = await data.get("source_views", source.id, "latest")
                if index is None:
                    return None
                key = str(index.unpack()["snapshot"])
            return await data.get("source_views", source.id, key)

    @staticmethod
    def _owner(ctx: RequestContext, source: Ref, snapshot: Ref) -> str:
        if (
            ctx.tenant != source.tenant
            or ctx.tenant != snapshot.tenant
            or source.kind != "source"
            or snapshot.kind != "other_registered"
            or snapshot.revision != 1
        ):
            raise InvalidValue("Invalid source or snapshot identity.")
        return source.id + "/" + snapshot.id

    async def entry(
        self, context: RequestContext, source: Ref, snapshot: Ref, locator: str
    ) -> ManifestEntry:
        owner = self._owner(context, source, snapshot)
        async with transaction(self.store, context, False) as unit:
            doc = await (await source_data(unit)).get("source_entries", owner, locator)
        if doc is None:
            raise MissingRecord("Locator unavailable in this snapshot.")
        entry = ManifestEntry.from_document(doc)
        if entry.locator != locator:
            raise StorageIntegrity("The manifest entry has a different locator.")
        return entry

    async def page(
        self,
        context: RequestContext,
        source: Ref,
        snapshot: Ref,
        section: Section,
        after: str,
        limit: int,
    ) -> dict[str, JsonObject]:
        owner = self._owner(context, source, snapshot)
        async with transaction(self.store, context, False) as unit:
            return await (await source_data(unit)).page(section, owner, after, limit)

    async def publish(
        self, context: RequestContext, source: Ref, snapshot: Snapshot, document: JsonObject
    ) -> None:
        """Publish a connector's own header using the existing archive interface."""
        await self.publish_manifest(context, source, snapshot, document, Capture({}))

    async def publish_manifest(
        self,
        context: RequestContext,
        source: Ref,
        snapshot: Snapshot,
        header: JsonObject,
        capture: Capture,
    ) -> None:
        if (
            snapshot.source != source
            or snapshot.tenant != context.tenant
            or context.tenant != source.tenant
        ):
            raise InvalidValue("Snapshot source mismatch.")
        owner = self._owner(
            context, source, Ref("other_registered", snapshot.id, 1, context.tenant)
        )
        for address, content in capture.blobs.items():
            if await self.blobs.put(context, content) != address:
                raise StorageIntegrity("The blob store returned an unexpected address.")
        async with transaction(self.store, context) as unit:
            data = await self._active(unit, source)
            prior = await data.get("source_views", source.id, snapshot.id)
            if prior is not None:
                if prior != header:
                    raise StorageConflict("A captured snapshot cannot be replaced.")
                return
            header_fields = header.unpack()
            if "previous" in header_fields:
                latest = await data.get("source_views", source.id, "latest")
                if (latest.unpack()["snapshot"] if latest else None) != header_fields["previous"]:
                    raise StorageConflict("Another capture advanced this source.")
            for locator, entry in capture.items.items():
                await data.put("source_entries", owner, locator, entry.document())
            for key, page in capture.pages.items():
                await data.put("source_pages", owner, key, page)
            await data.put("source_views", source.id, snapshot.id, header)
            await data.put(
                "source_views", source.id, "latest", JsonObject({"snapshot": snapshot.id})
            )
