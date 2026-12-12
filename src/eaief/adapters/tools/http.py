"""Declared POST endpoints. HTTPPost vets destinations and follows no redirect."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import cast

from pydantic import JsonValue

from eaief.adapters.http import HTTPPost, Limits
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import ConfigurationError
from eaief.model import JsonObject
from eaief.ports.tool_dispatch import (
    ToolHandoff,
    ToolObservationUnavailable,
    ToolOutcomeUnknown,
    ToolTargetRefused,
)

from .base import BoundTool, arguments, operation


@dataclass(frozen=True, kw_only=True)
class HTTPTool(BoundTool):
    """POST to declared endpoints and recognise only exact configured business refusals."""

    endpoints: Mapping[str, str]
    allow_hosts: frozenset[str]
    key_header: str
    fence_header: str
    credential_header: str
    refusals: Mapping[str, JsonObject] = field(default_factory=dict)
    limits: Limits = field(default_factory=Limits)

    def __post_init__(self) -> None:
        self.check_operations(self.endpoints)
        headers = {
            self.key_header.lower(),
            self.fence_header.lower(),
            self.credential_header.lower(),
        }
        if len(headers) != 3 or headers & {
            "host",
            "content-length",
            "transfer-encoding",
            "content-type",
            "connection",
            "",
        }:
            raise ConfigurationError("Choose three distinct application headers.")
        for code, evidence in self.refusals.items():
            if (
                not code.isascii()
                or len(code) != 3
                or not code.isdigit()
                or not 400 <= int(code) < 500
                or int(code) in (401, 403, 408, 429)
                or not evidence.unpack()
            ):
                raise ConfigurationError("Declare an exact business refusal and response body.")
        object.__setattr__(self, "refusals", MappingProxyType(dict(self.refusals)))
        for url in self.endpoints.values():
            HTTPPost(url, self.allow_hosts, self.limits)
        object.__setattr__(self, "endpoints", MappingProxyType(dict(self.endpoints)))

    async def _exchange(self, hand: ToolHandoff) -> JsonValue:
        client = HTTPPost(self.endpoints[operation(hand)], self.allow_hosts, self.limits)
        headers = {
            "Content-Type": "application/json",
            self.key_header: hand.idempotency_key,
            self.fence_header: str(hand.fence),
        }
        if "token" in hand.credentials:
            headers[self.credential_header] = hand.credentials["token"].get_secret_value()
        status, body = await client.post(canonical_json(arguments(hand)), headers)
        if status == 404 and hand.phase in ("status", "readback"):
            raise ToolObservationUnavailable()
        expected = self.refusals.get(str(status))
        if expected and hand.phase in ("submit", "replay", "compensate"):
            if body == canonical_json(expected.unpack()):
                raise ToolTargetRefused(JsonObject({"status": status, "body": expected.unpack()}))
        if not 200 <= status < 300:
            raise ToolOutcomeUnknown()
        return cast(JsonValue, json.loads(body))
