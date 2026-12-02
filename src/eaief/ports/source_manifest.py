"""Bounded source archive values shared by connectors and the governed storage service."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Literal, Protocol, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, Snapshot, SourceRecord
from eaief.model.port_types import RecordRefusal
from eaief.ports.storage import BlobStore

Section = Literal["source_entries", "source_pages"]
MANIFEST_PAGE_SIZE = 128


def byte_address(raw: bytes) -> str:
    return "sha256:" + sha256(raw).hexdigest()


@dataclass(frozen=True)
class ManifestEntry:
    """One locator and its blob address or a record-local refusal."""

    locator: str
    media_type: str
    size: int | None
    content_digest: str | None
    refusal: RecordRefusal | None = None
    metadata: JsonObject = field(default_factory=lambda: JsonObject({}))

    def __post_init__(self) -> None:
        if self.refusal is None:
            if self.content_digest is None or self.size is None:
                raise StorageIntegrity("An accepted manifest entry requires a measured blob.")
        elif (self.content_digest, self.size) != (
            self.refusal.content_digest,
            self.refusal.observed_size,
        ):
            raise StorageIntegrity("The manifest disagrees with its refusal.")

    def document(self) -> JsonObject:
        return JsonObject(
            {
                "locator": self.locator,
                "media_type": self.media_type,
                "size": self.size,
                "content_digest": self.content_digest,
                "metadata": self.metadata.unpack(),
                "refusal": self.refusal.model_dump(mode="json") if self.refusal else None,
            }
        )

    @classmethod
    def from_document(cls, document: JsonObject) -> "ManifestEntry":
        values = document.unpack()
        locator, media = values.get("locator"), values.get("media_type")
        size, address = values.get("size"), values.get("content_digest")
        metadata, refusal = values.get("metadata"), values.get("refusal")
        if (
            not isinstance(locator, str)
            or not locator.strip()
            or not isinstance(media, str)
            or not media.strip()
            or not isinstance(metadata, dict)
            or (size is not None and (type(size) is not int or size < 0))
            or (
                address is not None
                and (
                    not isinstance(address, str) or not re.fullmatch("sha256:[0-9a-f]{64}", address)
                )
            )
        ):
            raise StorageIntegrity("Invalid stored manifest entry.")
        return cls(
            locator,
            media,
            size,
            address,
            RecordRefusal.model_validate(refusal) if refusal is not None else None,
            JsonObject(metadata),
        )

    async def record(self, ctx: RequestContext, snapshot: Ref, blobs: BlobStore) -> SourceRecord:
        if self.refusal is not None:
            return SourceRecord(
                locator=self.locator,
                snapshot=snapshot,
                media_type=self.media_type,
                acl=(),
                content="",
                refusal=self.refusal,
            )
        assert self.content_digest is not None
        raw = await blobs.get(ctx, self.content_digest)
        if byte_address(raw) != self.content_digest or len(raw) != self.size:
            raise StorageIntegrity("The retrieved bytes disagree with the manifest.")
        record = SourceRecord.from_bytes(
            locator=self.locator, snapshot=snapshot, media_type=self.media_type, acl=(), raw=raw
        )
        metadata = self.metadata.unpack()
        if "classification" in metadata or "acl" in metadata:
            from eaief.kernel.canonical import canonical_json

            return SourceRecord.model_validate_json(
                canonical_json(
                    record.model_dump(mode="json")
                    | {
                        "classification": metadata.get("classification"),
                        "acl": metadata.get("acl", []),
                    }
                )
            )
        return record


@dataclass
class Capture:
    """Transient inventory. Only entries and page state belong in the manifest transaction."""

    items: dict[str, ManifestEntry]
    metadata: JsonObject = field(default_factory=lambda: JsonObject({}))
    pages: dict[str, JsonObject] = field(default_factory=dict)
    version: str | None = None
    blobs: dict[str, bytes] = field(default_factory=dict, repr=False)


@runtime_checkable
class ManifestArchive(Protocol):
    """Publish an entire manifest atomically and seek its source-scoped entries."""

    @property
    def blobs(self) -> BlobStore: ...

    async def load(self, context: RequestContext, source: Ref, key: str) -> JsonObject | None: ...

    async def entry(
        self, context: RequestContext, source: Ref, snapshot: Ref, locator: str
    ) -> ManifestEntry: ...

    async def page(
        self,
        context: RequestContext,
        source: Ref,
        snapshot: Ref,
        section: Section,
        after: str,
        limit: int,
    ) -> Mapping[str, JsonObject]: ...

    async def publish_manifest(
        self,
        context: RequestContext,
        source: Ref,
        snapshot: Snapshot,
        header: JsonObject,
        capture: Capture,
    ) -> None: ...
