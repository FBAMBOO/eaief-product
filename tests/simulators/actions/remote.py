"""A real SDK server on memory streams with a server-side call record."""

from contextlib import asynccontextmanager
from datetime import timedelta


class Remote:
    def __init__(self, cap, clock, mode="matched", reply=None):
        from mcp import types
        from mcp.server import Server

        self.mode = mode
        self.sessions = []
        self.calls = []
        self.listings = []
        self.server = Server("workshop")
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
                result = types.CallToolResult(content=[], structuredContent=value)
            else:
                result = types.CallToolResult(
                    content=[types.TextContent(type="text", text=value or "unavailable")],
                    isError=value is None,
                )
            return types.ServerResult(result)

        self.server.request_handlers[types.ListToolsRequest] = listing
        self.server.request_handlers[types.CallToolRequest] = call

    @asynccontextmanager
    async def connect(self, credentials, deadline):
        from mcp.shared.memory import create_connected_server_and_client_session

        self.sessions.append(tuple(s.get_secret_value() for s in credentials.values()))
        async with create_connected_server_and_client_session(self.server) as client:
            yield client
