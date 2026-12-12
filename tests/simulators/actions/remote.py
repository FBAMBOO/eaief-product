"""Record server requests on memory streams or a local client in the core-only suite."""

import os
from contextlib import asynccontextmanager
from datetime import timedelta
from importlib.util import find_spec
from types import SimpleNamespace

from pydantic import BaseModel

from eaief.adapters.tools import mcp


class Message(BaseModel, extra="allow"):
    """Encode synthetic response fields for the adapter's normal size checks."""


class LocalClient:
    """Exercise the adapter when the standard store jobs have no optional SDK."""

    def __init__(self, remote):
        self.remote = remote

    async def list_tools(self, *, params):
        return await self.remote.listing(SimpleNamespace(params=params))

    async def send_request(self, request, result_type):
        assert result_type is Message
        return await self.remote.call(request)


def local_messages(name):
    assert name == "mcp.types"

    def parameters(*, name, arguments, _meta):
        return SimpleNamespace(name=name, arguments=arguments, meta=Message(**_meta))

    return SimpleNamespace(
        PaginatedRequestParams=SimpleNamespace,
        ClientRequest=lambda request: request,
        CallToolRequest=SimpleNamespace,
        CallToolRequestParams=parameters,
        Tool=Message,
        TextContent=Message,
        ListToolsResult=Message,
        CallToolResult=Message,
        ServerResult=lambda result: result,
    )


class Remote:
    def __init__(self, monkeypatch, cap, clock, mode="matched", reply=None):
        if find_spec("mcp") is not None or os.environ.get("EAIEF_TEST_REQUIRE_MCP") == "1":
            from mcp import types
            from mcp.server import Server

            self.server = Server("workshop")
        else:
            self.server = None
            monkeypatch.setattr(mcp, "import_module", local_messages)
            types = local_messages("mcp.types")

        self.mode = mode
        self.sessions = []
        self.calls = []
        self.listings = []
        self.reply = reply

        async def listing(request):
            self.listings.append(request.params.cursor)
            if self.mode == "late":
                clock.advance(timedelta(seconds=31))
            if self.mode == "unavailable":
                raise RuntimeError("Unavailable")
            tools = [
                types.Tool(
                    name="observe",
                    inputSchema=cap.input_schema.unpack(),
                    outputSchema={} if self.mode == "mismatch" else cap.output_schema.unpack(),
                    description="a" * 5000 if self.mode == "oversize" else None,
                )
            ]
            if self.mode == "ambiguous":
                tools *= 2
            if self.mode == "absent" or (self.mode == "pagination" and request.params.cursor):
                tools.clear()
            page = types.ListToolsResult(
                tools=tools, nextCursor="more" if self.mode == "pagination" else None
            )
            return types.ServerResult(page)

        async def call(request):
            p = request.params
            self.calls.append((p.name, p.arguments, p.meta.model_dump()["eaief"]))
            value = self.reply(*self.calls[-1]) if self.reply else "Recorded"
            if isinstance(value, dict):
                result = types.CallToolResult(content=[], structuredContent=value, isError=False)
            else:
                result = types.CallToolResult(
                    content=[types.TextContent(type="text", text=value or "unavailable")],
                    isError=value is None,
                    structuredContent=None,
                )
            return types.ServerResult(result)

        if self.server is None:
            self.listing, self.call = listing, call
        else:
            self.server.request_handlers[types.ListToolsRequest] = listing
            self.server.request_handlers[types.CallToolRequest] = call

    @asynccontextmanager
    async def connect(self, credentials, deadline):
        self.sessions.append(tuple(s.get_secret_value() for s in credentials.values()))
        if self.server is None:
            yield LocalClient(self)
            return

        from mcp.shared.memory import create_connected_server_and_client_session

        async with create_connected_server_and_client_session(self.server) as client:
            yield client
