"""Shared snapshot reads and seek pagination over immutable, bounded source captures."""

from collections.abc import AsyncIterator
from hashlib import sha256
from importlib.metadata import version
from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from eaief.adapters.parsers.core import MEDIA, decode_text, media_parts
from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue, MissingRecord, StorageIntegrity
from eaief.kernel.ids import IdGenerator, parse_id
from eaief.kernel.refs import Ref
from eaief.kernel.source_errors import SourceRefused, SourceRule
from eaief.model import (
    ChangeCursor,
    JsonObject,
    Snapshot,
    SourceCapabilities,
    SourcePage,
    SourceRecord,
    Tombstone,
)
from eaief.model.base import Value
from eaief.model.governance import AdapterManifest
from eaief.model.port_types import Health, RecordRefusal, RefusalReason, SearchQuery
from eaief.ports.source_manifest import (
    MANIFEST_PAGE_SIZE,
    Capture,
    ManifestArchive,
    ManifestEntry,
    Section,
    byte_address,
)
from eaief.ports.source_runtime import FeedPosition, SourceBinding, check_locator


class Options(BaseModel):
    """Common capture budgets; every adapter rejects unknown configuration."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)
    max_records: int = Field(default=1000, gt=0)
    max_record_bytes: int = Field(default=1048576, gt=0)
    max_snapshot_bytes: int = Field(default=16777216, gt=0)


class Inventory:
    """Measure and classify each observation before publishing any manifest rows."""

    def __init__(self, options: Options) -> None:
        self.options = options
        self.items: dict[str, ManifestEntry] = {}
        self.blobs: dict[str, bytes] = {}
        self.size = 0
        self.count = 0

    def add(self, locator: str, media: str, raw: bytes, *, page: str | None = None) -> None:
        size = len(raw)
        address = byte_address(raw)
        if not media.strip() or not media.isascii() or not media.isprintable():
            self.refuse(
                locator, "application/octet-stream", "invalid_record", size, address, page=page
            )
            return
        if size > self.options.max_record_bytes:
            self.refuse(locator, media, "oversized", size, address, page=page)
            return
        try:
            name, encoding = media_parts(media)
            if name.startswith("text/") or name in MEDIA["json"] | MEDIA["jsonl"]:
                decode_text(raw, encoding, size * 4)
        except InvalidValue:
            self.refuse(locator, media, "undecodable", size, address, page=page)
        else:
            self.restore(
                ManifestEntry(
                    locator=self.key(locator),
                    media_type=media,
                    content_digest=address,
                    size=size,
                    metadata=self.metadata(page),
                ),
                original=locator,
            )
        self.blobs[address] = raw

    @staticmethod
    def metadata(page: str | None) -> JsonObject:
        return JsonObject({"page": page} if page else {})

    @staticmethod
    def key(locator: str) -> str:
        try:
            check_locator(locator)
            locator.encode("utf-8")
            return locator
        except (InvalidValue, UnicodeError):
            return "~refused/" + sha256(locator.encode("utf-8", "surrogatepass")).hexdigest()

    def refuse(
        self,
        locator: str,
        media: str,
        reason: RefusalReason,
        size: int | None = None,
        address: str | None = None,
        *,
        page: str | None = None,
    ) -> None:
        entry = ManifestEntry(
            locator=self.key(locator),
            media_type=media,
            size=size,
            content_digest=address,
            metadata=self.metadata(page),
            refusal=RecordRefusal(reason=reason, observed_size=size, content_digest=address),
        )
        self.restore(entry, original=locator)

    def restore(self, entry: ManifestEntry, *, original: str | None = None) -> None:
        self.count += 1
        if self.count > self.options.max_records:
            raise SourceRefused(SourceRule.MAX_RECORDS)
        if entry.content_digest and (entry.refusal is None or entry.refusal.reason != "oversized"):
            self.size += entry.size or 0
            if self.size > self.options.max_snapshot_bytes:
                raise SourceRefused(SourceRule.MAX_SNAPSHOT_BYTES)
        reason: RefusalReason | None = None
        if entry.locator in self.items:
            reason = "duplicate_locator"
        elif original is not None and entry.locator != original:
            reason = "invalid_locator"
        if reason is not None:
            # Conflicting identities cannot deliver either candidate as a valid record.
            entry = ManifestEntry(
                locator=entry.locator,
                media_type=entry.media_type,
                size=None,
                content_digest=None,
                metadata=entry.metadata,
                refusal=RecordRefusal(reason=reason),
            )
        self.items[entry.locator] = entry

    def finish(
        self,
        *,
        metadata: JsonObject | None = None,
        pages: dict[str, JsonObject] | None = None,
        version: str | None = None,
    ) -> Capture:
        # An ambiguous or invalid identity must not publish its discarded bytes.
        staged = {
            item.content_digest: self.blobs[item.content_digest]
            for item in self.items.values()
            if item.content_digest in self.blobs
        }
        return Capture(self.items, metadata or JsonObject({}), pages or {}, version, staged)


class Header(Value):
    snapshot: Snapshot
    previous: str | None = None
    fingerprint: str
    metadata: JsonObject


def _deletion_id(position: FeedPosition, locator: str) -> str:
    """Keep deletion identities stable across retries for this pair of immutable views."""
    address = bytearray(
        sha256(canonical_json([position.before, position.after, locator])).digest()[:16]
    )
    address[:6] = parse_id(position.after, expected_prefix="snp").bytes[:6]
    address[6] = (address[6] & 0x0F) | 0x70
    address[8] = (address[8] & 0x3F) | 0x80
    return "tmb_" + str(UUID(bytes=bytes(address)))


class SnapshotConnector:
    """Implement the source port over complete captures. A failed capture is never published."""

    name: ClassVar[str]
    operations = ("discover", "fetch", "search", "change_feed", "tombstones", "verify_acl")

    def __init__(self, options: Options, binding: SourceBinding) -> None:
        self.options = options
        self.binding = binding
        self.ids = IdGenerator(binding.clock)
        self.closed = False

    def check(self, context: RequestContext) -> None:
        if self.closed or self.binding.source.tenant != context.tenant:
            raise InvalidValue("Source access is unavailable.")

    async def capture(self, context: RequestContext, previous: Capture | None) -> Capture:
        raise NotImplementedError

    async def describe(self, context: RequestContext) -> AdapterManifest:
        self.check(context)
        return AdapterManifest(
            id=self.ids.new("adp"),
            tenant=context.tenant,
            revision=1,
            created_at=self.binding.clock.now(),
            created_by=context.principal,
            name=self.name,
            version=version("eaief"),
            port="SourceConnector",
            capabilities=self.operations,
            control_modes=(),
            observable_fields=("locator", "media_type", "content"),
            limitations=(),
        )

    async def capabilities(self, context: RequestContext) -> SourceCapabilities:
        self.check(context)
        return SourceCapabilities(operations=self.operations, consistency="version_pinned")

    async def probe(self, context: RequestContext) -> Health:
        self.check(context)
        await self.capture(context, None)
        return Health(status="healthy")

    async def health(self, context: RequestContext) -> Health:
        return await self.probe(context)

    @property
    def archive(self) -> ManifestArchive:
        if self.binding.manifests is not None:
            return self.binding.manifests
        if isinstance(self.binding.archive, ManifestArchive):
            return self.binding.archive
        raise ConfigurationError("Supply manifest storage when binding a built-in source.")

    def _ref(self, ctx: RequestContext, identifier: str) -> Ref:
        return Ref("other_registered", identifier, 1, ctx.tenant)

    def _check_ref(self, ctx: RequestContext, ref: Ref) -> None:
        self.check(ctx)
        if ref.kind != "other_registered" or ref.tenant != ctx.tenant or ref.revision != 1:
            raise InvalidValue("Invalid snapshot reference.")
        parse_id(ref.id, expected_prefix="snp")

    async def _load(self, ctx: RequestContext, key: str) -> Header | None:
        self.check(ctx)
        doc = await self.archive.load(ctx, self.binding.source, key)
        if doc is None:
            return None
        header = Header.model_validate_json(canonical_json(doc.unpack()))
        snap = header.snapshot
        if (
            snap.tenant != ctx.tenant
            or snap.source.id != self.binding.source.id
            or snap.source.tenant != ctx.tenant
            or key not in ("latest", snap.id)
        ):
            raise InvalidValue("The snapshot belongs to a different source.")
        return header

    async def _view(self, ctx: RequestContext, ref: Ref) -> Header:
        self._check_ref(ctx, ref)
        header = await self._load(ctx, ref.id)
        if header is None:
            raise MissingRecord("Snapshot unavailable.")
        return header

    async def _rows(
        self,
        ctx: RequestContext,
        ref: Ref,
        section: Section,
        after: str = "",
        batch: int = MANIFEST_PAGE_SIZE,
    ) -> AsyncIterator[tuple[str, JsonObject]]:
        while True:
            rows = await self.archive.page(ctx, self.binding.source, ref, section, after, batch)
            for after, doc in rows.items():
                yield after, doc
            if len(rows) < batch:
                break

    async def _entries(
        self, ctx: RequestContext, ref: Ref, after: str = "", batch: int = MANIFEST_PAGE_SIZE
    ) -> AsyncIterator[ManifestEntry]:
        async for key, doc in self._rows(ctx, ref, "source_entries", after, batch):
            entry = ManifestEntry.from_document(doc)
            if entry.locator != key:
                raise StorageIntegrity("The manifest entry has a different locator.")
            yield entry

    uses_previous: ClassVar[bool] = False

    async def snapshot(self, context: RequestContext) -> Snapshot:
        prior = await self._load(context, "latest")
        previous = None
        same_source = prior is not None and prior.snapshot.source == self.binding.source
        if self.uses_previous and prior is not None and same_source:
            ref = self._ref(context, prior.snapshot.id)
            items = {entry.locator: entry async for entry in self._entries(context, ref)}
            pages = {key: page async for key, page in self._rows(context, ref, "source_pages")}
            previous = Capture(items, prior.metadata, pages)
        capture = await self.capture(context, previous)
        fingerprint = digest(
            {
                "entries": {k: v.document().unpack() for k, v in capture.items.items()},
                "metadata": capture.metadata.unpack(),
                "pages": {k: v.unpack() for k, v in capture.pages.items()},
                "version": capture.version,
            }
        )
        if prior and same_source and prior.fingerprint == fingerprint:
            return prior.snapshot
        now = self.binding.clock.now()
        snap = Snapshot(
            id=self.ids.new("snp"),
            tenant=context.tenant,
            revision=1,
            created_at=now,
            created_by=context.principal,
            source=self.binding.source,
            observed_at=now,
            version=capture.version or fingerprint,
        )
        header = Header(
            snapshot=snap,
            previous=prior.snapshot.id if prior else None,
            fingerprint=fingerprint,
            metadata=capture.metadata,
        )
        await self.archive.publish_manifest(
            context, self.binding.source, snap, JsonObject(header.model_dump(mode="json")), capture
        )
        return snap

    @staticmethod
    def _batch(limit: int) -> int:
        if type(limit) is not int or limit < 1:
            raise InvalidValue("Choose a positive page size.")
        return min(limit + 1, MANIFEST_PAGE_SIZE)

    async def _page(
        self,
        ctx: RequestContext,
        ref: Ref,
        pos: FeedPosition,
        entries: AsyncIterator[ManifestEntry],
        limit: int,
    ) -> SourcePage:
        records: list[SourceRecord] = []
        async for entry in entries:
            if len(records) == limit:
                return SourcePage(
                    records=tuple(records),
                    next_cursor=FeedPosition(pos.before, pos.after, records[-1].locator).encode(),
                )
            records.append(await entry.record(ctx, ref, self.archive.blobs))
        return SourcePage(records=tuple(records))

    async def discover(
        self, context: RequestContext, snapshot: Ref, cursor: str | None, limit: int
    ) -> SourcePage:
        await self._view(context, snapshot)
        pos = FeedPosition.decode(cursor) if cursor else FeedPosition(None, snapshot.id)
        if pos.after != snapshot.id or pos.before is not None:
            raise InvalidValue("Discovery cursor belongs to a different view.")
        entries = self._entries(context, snapshot, pos.last, self._batch(limit))
        return await self._page(context, snapshot, pos, entries, limit)

    async def fetch(self, context: RequestContext, snapshot: Ref, locator: str) -> SourceRecord:
        check_locator(locator)
        self._check_ref(context, snapshot)
        entry = await self.archive.entry(context, self.binding.source, snapshot, locator)
        return await entry.record(context, snapshot, self.archive.blobs)

    async def search(
        self, context: RequestContext, snapshot: Ref, query: SearchQuery
    ) -> SourcePage:
        if query.filters or query.vector:
            raise InvalidValue("This connector supports lexical locator searches.")
        await self._view(context, snapshot)
        match = query.text.casefold()
        found = []
        async for entry in self._entries(context, snapshot):
            if match in entry.locator.casefold():
                found.append(await entry.record(context, snapshot, self.archive.blobs))
                if len(found) == query.limit:
                    break
        return SourcePage(records=tuple(found))

    async def _difference(
        self, ctx: RequestContext, cursor: ChangeCursor
    ) -> tuple[FeedPosition, Snapshot]:
        self.check(ctx)
        if (
            cursor.tenant != ctx.tenant
            or cursor.source.id != self.binding.source.id
            or cursor.source.tenant != ctx.tenant
        ):
            raise InvalidValue("The change cursor belongs to a different source.")
        pos = FeedPosition.decode(cursor.position)
        if pos.before is not None:
            await self._view(ctx, self._ref(ctx, pos.before))
        after = await self._view(ctx, self._ref(ctx, pos.after))
        return pos, after.snapshot

    async def _diff_entries(
        self, ctx: RequestContext, pos: FeedPosition, deletions: bool, batch: int
    ) -> AsyncIterator[ManifestEntry]:
        # Merge ordered metadata streams. Unchanged and deleted records need no blob reads.
        first, second = (pos.before, pos.after) if deletions else (pos.after, pos.before)
        if first is None:
            return
        others = self._entries(ctx, self._ref(ctx, second), pos.last, batch) if second else None
        compare = await anext(others, None) if others else None
        async for entry in self._entries(ctx, self._ref(ctx, first), pos.last, batch):
            while compare and compare.locator < entry.locator and others:
                compare = await anext(others, None)
            if (
                compare is None
                or compare.locator != entry.locator
                or (not deletions and compare != entry)
            ):
                yield entry

    async def change_feed(
        self, context: RequestContext, cursor: ChangeCursor, limit: int
    ) -> SourcePage:
        pos, snap = await self._difference(context, cursor)
        entries = self._diff_entries(context, pos, False, self._batch(limit))
        return await self._page(context, self._ref(context, snap.id), pos, entries, limit)

    async def tombstones(
        self, context: RequestContext, cursor: ChangeCursor, limit: int
    ) -> tuple[Tombstone, ...]:
        pos, snap = await self._difference(context, cursor)
        removed = []
        async for entry in self._diff_entries(context, pos, True, self._batch(limit)):
            key = entry.locator
            removed.append(
                Tombstone(
                    id=_deletion_id(pos, key),
                    tenant=context.tenant,
                    revision=1,
                    created_at=snap.observed_at,
                    created_by=snap.created_by,
                    source=snap.source,
                    locator=key,
                    deleted_at=snap.observed_at,
                    position=FeedPosition(pos.before, pos.after, key).encode(),
                )
            )
            if len(removed) == limit:
                break
        return tuple(removed)

    async def verify_acl(self, context: RequestContext, locator: str) -> bool:
        check_locator(locator)
        current = await self._load(context, "latest")
        if current is None:
            return False
        try:
            entry = await self.archive.entry(
                context, self.binding.source, self._ref(context, current.snapshot.id), locator
            )
        except MissingRecord:
            return False
        return entry.refusal is None

    async def revoke(self, context: RequestContext, source: Ref) -> None:
        self.check(context)
        if (
            source.kind != "source"
            or source.id != self.binding.source.id
            or source.tenant != context.tenant
        ):
            raise InvalidValue("Cannot revoke a different source.")
        self.closed = True

    async def close(self, context: RequestContext) -> None:
        if context.tenant != self.binding.source.tenant:
            raise InvalidValue("Source access is unavailable.")
        self.closed = True
