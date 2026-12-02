"""Prepare bounded, untrusted source documents before opening the ingestion writer."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self, cast

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, DeliveryFailed, EAIEFError, InvalidValue
from eaief.kernel.plugins import Plugin
from eaief.kernel.source_errors import DocumentLimit
from eaief.model import JsonObject, SourceRecord, TextSegment, TypedPayload
from eaief.model.base import Positive, Value
from eaief.model.information import Classification
from eaief.model.payloads import SOURCE_DOCUMENT, check_schema, validate_instance
from eaief.ports import Parser
from eaief.ports.source_manifest import ManifestEntry


class IntakeRules(Value):
    """Operator-supplied document limits and optional schema for JSON documents."""

    raw_bytes: Positive = 1_048_576
    expanded_bytes: Positive = 4_194_304
    depth: Positive = 64
    segments: Positive = 10_000
    json_schema: JsonObject | None = None

    @classmethod
    def read(cls, value: object) -> Self:
        rules = cls.model_validate(value)
        if rules.json_schema is not None:
            check_schema(rules.json_schema)
        return rules


@dataclass(frozen=True)
class Observation:
    record: SourceRecord
    address: str | None
    classification: Classification
    payload: TypedPayload | None = None
    reason: str | None = None
    exception_type: str | None = None


class Documents:
    """Select an installed parser by media type. Only complete, validated output is delivered."""

    def __init__(self, rules: IntakeRules, plugins: Mapping[str, Plugin]) -> None:
        self.rules = rules
        config = rules.model_dump(exclude={"json_schema"})
        self.parsers: dict[str, Parser] = {}
        for plugin in plugins.values():
            parser = cast(Parser, plugin.factory(config))
            for media in plugin.manifest.capabilities:
                if media in self.parsers:
                    raise ConfigurationError("More than one parser claims the same media type.")
                self.parsers[media] = parser

    async def inspect(
        self,
        ctx: RequestContext,
        record: SourceRecord,
        entry: ManifestEntry,
        ceiling: Classification,
        allowed: frozenset[str],
    ) -> Observation:
        declared = record.classification or ceiling
        sha = entry.content_digest

        def refused(reason: str, exception_type: str | None = None) -> Observation:
            return Observation(record, sha, declared, reason=reason, exception_type=exception_type)

        if entry.refusal is not None:
            return refused(entry.refusal.reason)
        if declared not in allowed:
            return refused("classification")
        if entry.size is None or entry.size > self.rules.raw_bytes:
            return refused("oversized")
        media, _, parameters = record.media_type.partition(";")
        media = media.strip().lower()
        parser = self.parsers.get(media)
        if parser is None:
            return refused("unsupported_media")
        try:
            raw = record.raw_bytes(self.rules.raw_bytes)
        except InvalidValue:
            return refused("parse_failure")
        try:
            if not await parser.supports(ctx, record.media_type):
                return refused("unsupported_media")
            segments = await parser.parse(ctx, record)
        except DocumentLimit as error:
            # Only these names are safe to store, including for third-party parsers.
            return refused(
                error.reason
                if error.reason in {"undecodable", "expanded_size", "nesting", "output_limit"}
                else "parse_failure"
            )
        except DeliveryFailed:
            # Destination and response-budget errors also inherit content/configuration types.
            raise
        except ConfigurationError:
            return refused("parser_unavailable")
        except InvalidValue:
            return refused("parse_failure")
        except (EAIEFError, OSError, MemoryError, RecursionError):
            raise
        except Exception as error:
            return refused("parser_exception", type(error).__name__)
        if type(segments) is not tuple or len(segments) > self.rules.segments:
            return refused("output_limit")
        seen: set[str] = set()
        size = 0
        for segment in segments:
            if (
                type(segment) is not TextSegment
                or segment.trust != "untrusted"
                or segment.locator in seen
            ):
                return refused("parse_failure")
            seen.add(segment.locator)
            try:
                size += len(segment.text.encode("utf-8"))
            except UnicodeEncodeError:
                return refused("parse_failure")
        if size > self.rules.expanded_bytes:
            return refused("output_limit")
        if media == "application/json" and self.rules.json_schema is not None:
            try:
                encoding = parameters.partition("=")[2].strip().strip('"') or "utf-8"
                validate_instance(self.rules.json_schema, json.loads(raw.decode(encoding)))
            except (InvalidValue, ValueError, LookupError):
                return refused("schema_failure")
        content = JsonObject(
            {
                "media_type": record.media_type,
                "segments": [s.model_dump(mode="json") for s in segments],
            }
        )
        return Observation(
            record,
            sha,
            declared,
            TypedPayload(type_id=SOURCE_DOCUMENT, type_revision=1, content=content),
        )
