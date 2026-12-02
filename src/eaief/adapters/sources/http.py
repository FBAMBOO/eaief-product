"""Paginated REST sources with conditional page retrieval and local OpenAPI operation selection."""

import base64
import json
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

from pydantic import Field, JsonValue, model_validator

from eaief.adapters.http import HTTPClient, Limits
from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import DeliveryFailed, InvalidValue
from eaief.kernel.source_errors import reject_authority
from eaief.model import JsonObject
from eaief.ports.source_runtime import SourceBinding, check_locator

from .base import Capture, Inventory, Options, SnapshotConnector


class HTTPOptions(Options):
    url: str
    allow_hosts: list[str]
    allow_http: bool = False
    locator: str | None = None
    openapi_file: str | None = None
    operation_id: str | None = None
    max_pages: int = Field(default=50, gt=0)

    @model_validator(mode="after")
    def address(self) -> "HTTPOptions":
        parts = urlsplit(self.url)
        if (
            parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or bool(self.operation_id) != bool(self.openapi_file)
        ):
            raise ValueError("Configure a credential-free URL and a local operation description.")
        if self.locator is not None:
            check_locator(self.locator)
        return self


def _operation(filename: str, operation: str, maximum: int) -> str:
    try:
        if "://" in filename:
            raise ValueError
        with Path(filename).open("rb") as source:
            raw = source.read(maximum + 1)
        if len(raw) > maximum:
            raise ValueError
        document = json.loads(raw)
        nodes = [document]
        while nodes:
            node = nodes.pop()
            if isinstance(node, dict):
                if "$ref" in node and (
                    not isinstance(node["$ref"], str) or not node["$ref"].startswith("#/")
                ):
                    raise ValueError
                nodes.extend(node.values())
            elif isinstance(node, list):
                nodes.extend(node)
        paths = [
            k
            for k, entry in document["paths"].items()
            if entry.get("get", {}).get("operationId") == operation
        ]
        if (
            len(paths) != 1
            or not paths[0].startswith("/")
            or paths[0].startswith("//")
            or any(c in paths[0] for c in "{}?#")
        ):
            raise ValueError
        check_locator(paths[0][1:])
        return str(paths[0])
    except (ValueError, OSError, TypeError, AttributeError, KeyError, RecursionError):
        pass
    raise InvalidValue("The local OpenAPI operation is unavailable.")


class HTTPConnector(SnapshotConnector):
    """Accept a single document or pages with records and an optional next page number."""

    name = "http"

    def __init__(self, options: HTTPOptions, binding: SourceBinding) -> None:
        super().__init__(options, binding)
        self.http = options
        self.client = HTTPClient(
            frozenset(options.allow_hosts),
            Limits(
                response_bytes=options.max_snapshot_bytes, expanded_bytes=options.max_snapshot_bytes
            ),
            allow_http=options.allow_http,
        )

    async def capture(self, context: RequestContext, previous: Capture | None) -> Capture:
        config = self.http
        url = config.url
        if config.openapi_file and config.operation_id:
            url = urljoin(
                url, _operation(config.openapi_file, config.operation_id, config.max_record_bytes)
            )
        cache = previous.metadata.unpack() if previous else {}
        pages: dict[str, JsonValue] = {}
        result = Inventory(config)
        number: int | None = None
        for _ in range(config.max_pages):
            target = url if number is None else url + "?" + urlencode({"page": number})
            key = digest(target)
            if key in pages:
                raise InvalidValue("Repeated HTTP page.")
            stored = cache.get(key)
            old = stored if isinstance(stored, dict) else {}
            headers: dict[str, str] = {}
            for field, header in (
                ("etag", "If-None-Match"),
                ("last-modified", "If-Modified-Since"),
            ):
                validator = old.get(field)
                if isinstance(validator, str):
                    headers[header] = validator
            if "authorization" in self.binding.references:
                headers["Authorization"] = await self.binding.secret("authorization")
            response = await self.client.get(target, headers)
            reject_authority(response.headers)
            if response.status == 304 and previous and old:
                locators = old.get("locators")
                if not isinstance(locators, list):
                    raise InvalidValue("Invalid cached HTTP page.")
                for locator in locators:
                    if not isinstance(locator, str) or locator not in previous.items:
                        raise InvalidValue("Invalid cached HTTP locator.")
                    result.restore(locator, previous.items[locator])
                following = old.get("next")
                pages[key] = old
            elif response.status == 200:
                locators = []
                following = None
                if config.locator:
                    result.add(
                        config.locator,
                        response.headers.get("content-type", "application/octet-stream"),
                        response.body,
                    )
                    locators.append(config.locator)
                else:
                    try:
                        page = json.loads(response.body)
                        reject_authority(page)
                        if not isinstance(page["records"], list) or set(page) - {"records", "next"}:
                            raise ValueError
                        for record in page["records"]:
                            reject_authority(record)
                            if set(record) - {
                                "locator",
                                "media_type",
                                "content",
                                "content_encoding",
                            }:
                                raise ValueError
                            locator, media, content = (
                                record["locator"],
                                record["media_type"],
                                record["content"],
                            )
                            if not all(isinstance(v, str) for v in (locator, media, content)):
                                raise ValueError
                            encoding = record.get("content_encoding", "utf-8")
                            if encoding not in ("utf-8", "base64"):
                                raise ValueError
                            raw = (
                                content.encode("utf-8")
                                if encoding == "utf-8"
                                else base64.b64decode(content, validate=True)
                            )
                            result.add(locator, media, raw)
                            locators.append(locator)
                        following = page.get("next")
                    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                        raise InvalidValue("Malformed HTTP source page.") from None
                pages[key] = {
                    "etag": response.headers.get("etag"),
                    "last-modified": response.headers.get("last-modified"),
                    "locators": locators,
                    "next": following,
                }
            else:
                raise DeliveryFailed("HTTP source did not deliver the requested page.")
            if following is None:
                return Capture(items=result.items, metadata=JsonObject(pages))
            if type(following) is not int or following < 1:
                raise InvalidValue("Invalid next HTTP page.")
            number = following
        raise InvalidValue("HTTP source exceeds the page limit.")
