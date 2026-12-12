"""A configured client of an MCP server. Never infer a tool name from an intent."""

from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from importlib import import_module
from types import MappingProxyType, ModuleType
from typing import Any, cast

from pydantic import JsonValue, SecretStr

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError
from eaief.model import JsonObject
from eaief.ports.tool_dispatch import (
    DiscoveryGrant,
    DiscoveryHandoff,
    Listing,
    ToolHandoff,
    ToolOutcomeUnknown,
    discover_with,
)

from .base import BoundTool, arguments, operation

Session = Callable[[Mapping[str, SecretStr], datetime], AbstractAsyncContextManager[Any]]


@dataclass(frozen=True, kw_only=True)
class MCPTool(BoundTool):
    """Use a trusted session factory and refuse construction without the optional SDK."""

    names: Mapping[str, str]
    connect: Session
    byte_limit: int
    page_limit: int
    _types: ModuleType = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        try:
            types = import_module("mcp.types")
        except ImportError:
            raise ConfigurationError("Install the mcp extra to construct this adapter.") from None
        self.check_operations(self.names)
        if (
            self.byte_limit < 1
            or self.page_limit < 1
            or not all(n.strip() for n in self.names.values())
        ):
            raise ConfigurationError("Choose fixed operation names and positive listing limits.")
        object.__setattr__(self, "names", MappingProxyType(dict(self.names)))
        object.__setattr__(self, "_types", types)

    async def discover(self, context: RequestContext, grant: DiscoveryGrant | None) -> Listing:
        """Read the bounded listing or reject an invalid discovery grant before setup."""
        return await discover_with(grant, context, self._list)

    async def _list(self, hand: DiscoveryHandoff) -> Listing:
        cursor = None
        found = None
        remaining = self.byte_limit
        async with self.connect(hand.credentials, hand.deadline) as session:
            for _ in range(self.page_limit):
                page = await session.list_tools(
                    params=self._types.PaginatedRequestParams(cursor=cursor)
                )
                remaining -= len(page.model_dump_json(by_alias=True, exclude_none=True).encode())
                if remaining < 0:
                    return Listing("oversize")
                for tool in page.tools:
                    if tool.name == self.names["submit"]:
                        if found is not None:
                            return Listing("ambiguous")
                        found = JsonObject({"input": tool.inputSchema, "output": tool.outputSchema})
                cursor = page.nextCursor
                if cursor is None:
                    return Listing("absent") if found is None else Listing("found", found)
        return Listing("pagination")

    async def _exchange(self, hand: ToolHandoff) -> JsonValue:
        types = self._types
        fields = arguments(hand)
        params = fields.pop("parameters")
        # ClientSession.call_tool can list tools again on a fresh session.
        # Send exactly one typed request and let the broker validate the result.
        request = types.ClientRequest(
            types.CallToolRequest(
                params=types.CallToolRequestParams(
                    name=self.names[operation(hand)], arguments=params, _meta={"eaief": fields}
                )
            )
        )
        async with self.connect(hand.credentials, hand.deadline) as session:
            answer = await session.send_request(request, types.CallToolResult)
            if answer.isError or len(answer.model_dump_json().encode()) > self.byte_limit:
                raise ToolOutcomeUnknown()
            if (
                answer.structuredContent is None
                and len(answer.content) == 1
                and answer.content[0].type == "text"
            ):
                return str(answer.content[0].text)
            return cast(JsonValue, answer.structuredContent)
