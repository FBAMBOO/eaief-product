"""Decode a bounded OpenAI-compatible event stream before validating its final result."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import DeliveryFailed
from eaief.model import ModelRequest

from ._transport import StreamAttempt
from .openai import ChatReply, decode_chat
from .validation import InvalidModelOutput, decode_json


async def event_data(body: AsyncIterator[tuple[bytes, bytes]]) -> AsyncIterator[str]:
    """Dispatch UTF-8 SSE data at blank lines, including CRLF split between HTTP reads."""
    line = bytearray()
    data: list[str] = []
    after_cr = False
    first = True
    async for _, piece in body:
        for byte in piece:
            if byte == 10 and after_cr:
                after_cr = False
                continue
            after_cr = byte == 13
            if byte not in (10, 13):
                line.append(byte)
                continue
            try:
                value = line.decode("utf-8-sig" if first else "utf-8")
            except UnicodeDecodeError:
                value = None
            if value is None:
                raise DeliveryFailed("The provider event stream is not UTF-8.")
            first = False
            line.clear()
            if not value:
                if data:
                    yield "\n".join(data)
                    data.clear()
                continue
            name, _, content = value.partition(":")
            if name == "data":
                data.append(content.removeprefix(" "))
    if line or data:
        raise DeliveryFailed("The provider event stream ended inside an event.")


@dataclass
class _Tool:
    identifier: str | None = None
    name: str = ""
    arguments: str = ""

    def append(self, item: dict[str, JsonValue], attempt: StreamAttempt, raw: str) -> None:
        key = item.get("id")
        kind = item.get("type")
        if key is not None:
            if not isinstance(key, str) or not key or self.identifier not in (None, key):
                raise InvalidModelOutput("Ambiguous streamed tool identifier.", raw)
            self.identifier = key
        function = item.get("function", {})
        if kind not in (None, "function") or not isinstance(function, dict):
            raise InvalidModelOutput("Invalid streamed tool function.", raw)
        name, arguments = function.get("name", ""), function.get("arguments", "")
        if not isinstance(name, str) or not isinstance(arguments, str):
            raise InvalidModelOutput("Invalid streamed tool fields.", raw)
        self.name += name
        self.arguments += arguments
        attempt.checked_text(self.name)
        attempt.checked_text(self.arguments)

    def wire(self) -> dict[str, JsonValue]:
        return {
            "id": self.identifier,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }


@dataclass
class ChatStream:
    """Accumulate exactly one choice and validate complete text and tools at the terminal marker."""

    text: str = field(default="", repr=False)
    emitted: int = 0
    model: str | None = None
    identifier: str | None = None
    finish_reason: str | None = None
    usage: dict[str, JsonValue] | None = None
    done: bool = False
    tools: dict[int, _Tool] = field(default_factory=dict, repr=False)

    def receive(self, raw: str, attempt: StreamAttempt) -> str:
        attempt.checked(raw)
        if self.done:
            raise InvalidModelOutput("Data followed the terminal stream marker.", raw)
        if raw == "[DONE]":
            self.done = True
            return ""
        chunk = decode_json(raw)
        if not isinstance(chunk, dict) or chunk.get("object") != "chat.completion.chunk":
            raise InvalidModelOutput("Expected a Chat Completions stream event.", raw)
        model, identifier = chunk.get("model"), chunk.get("id")
        if model is not None:
            if not isinstance(model, str) or not model.strip() or self.model not in (None, model):
                raise InvalidModelOutput("Inconsistent model in the event stream.", raw)
            self.model = model
        if identifier is not None:
            if (
                not isinstance(identifier, str)
                or not identifier
                or self.identifier not in (None, identifier)
            ):
                raise InvalidModelOutput(
                    "Inconsistent completion identity in the event stream.", raw
                )
            self.identifier = identifier
        usage = chunk.get("usage")
        if usage is not None:
            if not isinstance(usage, dict) or self.usage is not None:
                raise InvalidModelOutput("Invalid or repeated streamed usage.", raw)
            self.usage = usage
        choices = chunk.get("choices")
        if choices == [] and usage is not None and self.finish_reason is not None:
            return ""
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise InvalidModelOutput("Expected one streamed completion choice.", raw)
        choice = choices[0]
        delta = choice.get("delta")
        if (
            type(choice.get("index")) is not int
            or choice["index"] != 0
            or not isinstance(delta, dict)
            or self.finish_reason is not None
            or delta.get("role") not in (None, "assistant")
        ):
            raise InvalidModelOutput("Unexpected streamed completion choice.", raw)
        if delta.get("refusal") is not None or delta.get("function_call") is not None:
            raise InvalidModelOutput("The provider refused or supplied an unsupported call.", raw)
        self._tools(delta.get("tool_calls"), attempt, raw)
        reason = choice.get("finish_reason")
        if reason is not None:
            if reason not in ("stop", "tool_calls"):
                raise InvalidModelOutput(
                    "The provider did not complete the requested response.", raw
                )
            self.finish_reason = str(reason)
        content = delta.get("content")
        if content is None:
            return ""
        if not isinstance(content, str):
            raise InvalidModelOutput("Invalid text delta.", raw)
        # Check the concatenated undelivered suffix before changing retained observation text.
        tail = self.text[self.emitted :] + content
        safe = attempt.safe_prefix(tail)
        self.text += content
        self.emitted += safe
        return tail[:safe]

    def _tools(self, values: JsonValue, attempt: StreamAttempt, raw: str) -> None:
        if values is None:
            return
        if not isinstance(values, list):
            raise InvalidModelOutput("Expected a list of streamed tool calls.", raw)
        for item in values:
            if not isinstance(item, dict):
                raise InvalidModelOutput("Invalid streamed tool call.", raw)
            pos = item.get("index")
            if type(pos) is not int or pos < 0:
                raise InvalidModelOutput("Invalid streamed tool index.", raw)
            self.tools.setdefault(pos, _Tool()).append(item, attempt, raw)

    def result(self, request: ModelRequest, request_id: str) -> ChatReply:
        if not self.done or self.finish_reason is None:
            raise DeliveryFailed("The provider stream ended without a completed choice.")
        if sorted(self.tools) != list(range(len(self.tools))):
            raise InvalidModelOutput("Missing streamed tool index.", self.text)
        message: dict[str, JsonValue] = {
            "role": "assistant",
            "content": self.text,
            "tool_calls": [self.tools[i].wire() for i in sorted(self.tools)],
        }
        reply: dict[str, JsonValue] = {
            "object": "chat.completion",
            "model": self.model,
            "usage": self.usage,
            "choices": [{"index": 0, "finish_reason": self.finish_reason, "message": message}],
        }
        return decode_chat(request, request_id, canonical_json(reply).decode())
