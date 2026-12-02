"""Shared snapshot reads and seek pagination over immutable, bounded source captures."""

import base64
import json
from collections.abc import Iterable
from hashlib import sha256
from importlib.metadata import version
from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord
from eaief.kernel.ids import IdGenerator, parse_id
from eaief.kernel.refs import Ref
from eaief.kernel.source_errors import reject_authority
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
from eaief.model.port_types import Health, SearchQuery
from eaief.ports.source_runtime import FeedPosition, SourceBinding, check_locator


class Options(BaseModel):
    """Common capture budgets; every adapter rejects unknown configuration."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)
    max_records: int = Field(default=1000, gt=0)
    max_record_bytes: int = Field(default=1048576, gt=0)
    max_snapshot_bytes: int = Field(default=16777216, gt=0)


class Item(Value):
    """An exact source representation in an archived view."""

    media: str
    encoded: str = Field(repr=False)

    @property
    def byte_size(self) -> int:
        padding = len(self.encoded) - len(self.encoded.rstrip("="))
        return len(self.encoded) // 4 * 3 - padding

    @classmethod
    def from_bytes(cls, media: str, data: bytes) -> "Item":
        return cls(media=media, encoded=base64.b64encode(data).decode("ascii"))


class Inventory:
    """Bound bytes while collecting records, including records restored from a prior page."""

    def __init__(self, options: Options) -> None:
        self.options = options
        self.items: dict[str, Item] = {}
        self.size = 0

    def add(self, locator: str, media: str, raw: bytes) -> None:
        if len(raw) > self.options.max_record_bytes:
            raise InvalidValue("Record exceeds the source byte limit.")
        if media.split(";", 1)[0].strip() == "application/json":
            try:
                observed = json.loads(raw)
            except (ValueError, RecursionError):
                # Report parsing errors per record during ingestion.
                pass
            else:
                reject_authority(observed)
        self.restore(locator, Item.from_bytes(media, raw))

    def restore(self, locator: str, item: Item) -> None:
        check_locator(locator)
        self.size += item.byte_size
        if (
            locator in self.items
            or len(self.items) >= self.options.max_records
            or self.size > self.options.max_snapshot_bytes
        ):
            raise InvalidValue("Duplicate locator or source capture budget exceeded.")
        self.items[locator] = item


class Capture(Value):
    """Complete view with connector-owned continuation or conditional request metadata."""

    items: dict[str, Item] = Field(repr=False)
    metadata: JsonObject = Field(default_factory=lambda: JsonObject({}), repr=False)
    version: str | None = None


class View(Value):
    snapshot: Snapshot
    capture: Capture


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

    async def _load(self, context: RequestContext, key: str) -> View | None:
        self.check(context)
        doc = await self.binding.archive.load(context, self.binding.source, key)
        if doc is None:
            return None
        view = View.model_validate_json(canonical_json(doc.unpack()))
        snap = view.snapshot
        source = self.binding.source
        if (
            snap.tenant != source.tenant
            or snap.source.id != source.id
            or snap.source.tenant != source.tenant
            or key not in ("latest", snap.id)
        ):
            raise InvalidValue("The snapshot belongs to a different source.")
        return view

    async def snapshot(self, context: RequestContext) -> Snapshot:
        prior = await self._load(context, "latest")
        capture = await self.capture(
            context,
            prior.capture if prior and prior.snapshot.source == self.binding.source else None,
        )
        if prior and prior.capture == capture and prior.snapshot.source == self.binding.source:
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
            version=capture.version or digest(capture.model_dump(mode="json")),
        )
        await self.binding.archive.publish(
            context,
            self.binding.source,
            snap,
            JsonObject(View(snapshot=snap, capture=capture).model_dump(mode="json")),
        )
        return snap

    async def _view(self, ctx: RequestContext, ref: Ref) -> View:
        if ref.kind != "other_registered" or ref.tenant != ctx.tenant or ref.revision != 1:
            raise InvalidValue("Invalid snapshot reference.")
        view = await self._load(ctx, ref.id)
        if view is None or ref.id != view.snapshot.id:
            raise MissingRecord("Snapshot unavailable.")
        return view

    def _record(self, view: View, locator: str) -> SourceRecord:
        item = view.capture.items[locator]
        snap = view.snapshot
        return SourceRecord(
            locator=locator,
            snapshot=Ref("other_registered", snap.id, 1, snap.tenant),
            acl=(),
            media_type=item.media,
            content_encoding="base64",
            content=item.encoded,
        )

    def _keys(self, keys: Iterable[str], last: str, limit: int) -> list[str]:
        if type(limit) is not int or limit < 1:
            raise InvalidValue("Choose a positive page size.")
        return sorted(key for key in keys if key > last)[: limit + 1]

    async def discover(
        self, context: RequestContext, snapshot: Ref, cursor: str | None, limit: int
    ) -> SourcePage:
        view = await self._view(context, snapshot)
        pos = FeedPosition.decode(cursor) if cursor else FeedPosition(None, snapshot.id)
        if pos.after != snapshot.id or pos.before is not None:
            raise InvalidValue("Discovery cursor belongs to a different view.")
        keys = self._keys(view.capture.items, pos.last, limit)
        return SourcePage(
            records=tuple(self._record(view, k) for k in keys[:limit]),
            next_cursor=FeedPosition(None, snapshot.id, keys[limit - 1]).encode()
            if len(keys) > limit
            else None,
        )

    async def fetch(self, context: RequestContext, snapshot: Ref, locator: str) -> SourceRecord:
        check_locator(locator)
        view = await self._view(context, snapshot)
        if locator not in view.capture.items:
            raise MissingRecord("Locator unavailable in this snapshot.")
        return self._record(view, locator)

    async def search(
        self, context: RequestContext, snapshot: Ref, query: SearchQuery
    ) -> SourcePage:
        if query.filters or query.vector:
            raise InvalidValue("This connector supports lexical locator searches.")
        view = await self._view(context, snapshot)
        match = query.text.casefold()
        keys = sorted(k for k in view.capture.items if match in k.casefold())[: query.limit]
        return SourcePage(records=tuple(self._record(view, k) for k in keys))

    async def _difference(
        self, ctx: RequestContext, cursor: ChangeCursor
    ) -> tuple[FeedPosition, dict[str, Item], View]:
        self.check(ctx)
        if (
            cursor.tenant != ctx.tenant
            or cursor.source.id != self.binding.source.id
            or cursor.source.tenant != ctx.tenant
        ):
            raise InvalidValue("The change cursor belongs to a different source.")
        pos = FeedPosition.decode(cursor.position)
        after = await self._view(ctx, Ref("other_registered", pos.after, 1, ctx.tenant))
        before = (
            await self._view(ctx, Ref("other_registered", pos.before, 1, ctx.tenant))
            if pos.before
            else None
        )
        return pos, before.capture.items if before else {}, after

    async def change_feed(
        self, context: RequestContext, cursor: ChangeCursor, limit: int
    ) -> SourcePage:
        pos, before, after = await self._difference(context, cursor)
        changes = (k for k, v in after.capture.items.items() if before.get(k) != v)
        keys = self._keys(changes, pos.last, limit)
        return SourcePage(
            records=tuple(self._record(after, k) for k in keys[:limit]),
            next_cursor=FeedPosition(pos.before, pos.after, keys[limit - 1]).encode()
            if len(keys) > limit
            else None,
        )

    async def tombstones(
        self, context: RequestContext, cursor: ChangeCursor, limit: int
    ) -> tuple[Tombstone, ...]:
        pos, before, after = await self._difference(context, cursor)
        keys = self._keys(before.keys() - after.capture.items.keys(), pos.last, limit)
        return tuple(
            Tombstone(
                id=_deletion_id(pos, k),
                tenant=context.tenant,
                revision=1,
                created_at=after.snapshot.observed_at,
                created_by=after.snapshot.created_by,
                source=after.snapshot.source,
                locator=k,
                deleted_at=after.snapshot.observed_at,
                position=FeedPosition(pos.before, pos.after, k).encode(),
            )
            for k in keys[:limit]
        )

    async def verify_acl(self, context: RequestContext, locator: str) -> bool:
        check_locator(locator)
        current = await self._load(context, "latest")
        return bool(current and locator in current.capture.items)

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
