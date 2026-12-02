"""Paginated REST sources with conditional page retrieval and local OpenAPI operation selection."""

import base64
import json
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

from pydantic import Field, model_validator

from eaief.adapters.http import HTTPClient, Limits
from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import DeliveryFailed, InvalidValue
from eaief.kernel.source_errors import ResponseBudgetExceeded, SourceRefused, SourceRule
from eaief.model import JsonObject
from eaief.ports.source_manifest import Capture
from eaief.ports.source_runtime import SourceBinding, check_locator

from .base import Inventory, Options, SnapshotConnector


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
    uses_previous = True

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
        pages: dict[str, JsonObject] = {}
        result = Inventory(config)
        transferred = 0
        number: int | None = None
        for _ in range(config.max_pages):
            target = url if number is None else url + "?" + urlencode({"page": number})
            key = digest(target)
            if key in pages:
                raise InvalidValue("Repeated HTTP page.")
            old = previous.pages[key].unpack() if previous and key in previous.pages else {}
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
            try:
                response = await self.client.get(target, headers)
            except ResponseBudgetExceeded:
                raise SourceRefused(SourceRule.MAX_SNAPSHOT_BYTES) from None
            transferred += max(len(response.body), len(response.raw))
            if transferred > config.max_snapshot_bytes:
                raise SourceRefused(SourceRule.MAX_SNAPSHOT_BYTES)
            if response.status == 304 and previous and old:
                for item in previous.items.values():
                    if item.metadata.unpack().get("page") == key:
                        result.restore(item)
                following = old.get("next")
                pages[key] = previous.pages[key]
            elif response.status == 200:
                following = None
                if config.locator:
                    result.add(
                        config.locator,
                        response.headers.get("content-type", "application/octet-stream"),
                        response.body,
                        page=key,
                    )
                else:
                    try:
                        page = json.loads(response.body)
                        if not isinstance(page, dict) or not isinstance(page.get("records"), list):
                            raise ValueError
                    except (ValueError, RecursionError):
                        raise InvalidValue("Malformed HTTP source page.") from None
                    for index, record in enumerate(page["records"]):
                        self._document(result, key, index, record)
                    following = page.get("next")
                pages[key] = JsonObject(
                    {
                        "etag": response.headers.get("etag"),
                        "last-modified": response.headers.get("last-modified"),
                        "next": following,
                    }
                )
            else:
                raise DeliveryFailed("HTTP source did not deliver the requested page.")
            if following is None:
                return result.finish(pages=pages)
            if type(following) is not int or following < 1:
                raise InvalidValue("Invalid next HTTP page.")
            number = following
        raise SourceRefused(SourceRule.MAX_PAGES)

    @staticmethod
    def _document(result: Inventory, key: str, index: int, record: object) -> None:
        if not isinstance(record, dict) or not isinstance(record.get("locator"), str):
            result.refuse(
                f"~refused/http/{key[7:]}/{index}",
                "application/octet-stream",
                "invalid_record",
                page=key,
            )
            return
        locator = record["locator"]
        media, value = record.get("media_type"), record.get("content")
        if not isinstance(value, str) or not isinstance(media, str) or not media.strip():
            result.refuse(locator, "application/octet-stream", "invalid_record", page=key)
            return
        encoding = record.get("content_encoding", "utf-8")
        try:
            if encoding == "base64":
                raw = base64.b64decode(value, validate=True)
            elif encoding == "utf-8":
                raw = value.encode("utf-8")
            else:
                raise ValueError
        except (ValueError, UnicodeError):
            result.refuse(locator, media, "undecodable", page=key)
            return
        result.add(locator, media, raw, page=key)
