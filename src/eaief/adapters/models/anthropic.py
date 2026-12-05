"""Translate bounded Anthropic Messages replies into locally validated, untrusted output."""

from dataclasses import dataclass
from datetime import date

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import Clock
from eaief.kernel.errors import ConfigurationError, DeliveryFailed, InvalidValue
from eaief.model import JsonObject, ModelChunk, ModelRequest, TokenUsage
from eaief.ports.adapters import Tokenizer

from ._transport import ProviderPost, StreamAttempt
from .accounting import PriceTable
from .completion import HTTPModelProvider, ModelFeatures
from .openai import ChatReply, reported_tokens
from .validation import InvalidModelOutput, decode_json, tool_arguments, validate_output


@dataclass(frozen=True)
class MessagesOptions:
    protocol_version: str
    max_tokens: int

    def __post_init__(self) -> None:
        try:
            valid = date.fromisoformat(self.protocol_version).isoformat() == self.protocol_version
        except (TypeError, ValueError):
            valid = False
        if not valid or type(self.max_tokens) is not int or self.max_tokens < 1:
            raise ConfigurationError(
                "Configure a Messages protocol date and positive output limit."
            )


def messages_request(request: ModelRequest, max_tokens: int) -> bytes:
    turns: list[JsonValue] = []
    system: list[JsonValue] = []
    for msg in request.messages:
        if msg.role == "system" and not turns:
            system.append({"type": "text", "text": msg.content})
        elif msg.role in ("user", "assistant"):
            turns.append({"role": msg.role, "content": msg.content})
        else:
            raise InvalidValue(
                "Messages requires initial system instructions and identified tool results."
            )
    if not turns:
        raise InvalidValue("Messages requires at least one conversation turn.")
    data: dict[str, JsonValue] = {
        "model": request.model,
        "messages": turns,
        "max_tokens": max_tokens,
    }
    if system:
        data["system"] = system
    if request.stream:
        data["stream"] = True
    if request.output_schema is not None:
        data["output_config"] = {
            "format": {"type": "json_schema", "schema": request.output_schema.unpack()}
        }
    if request.tools:
        if len({tool.name for tool in request.tools}) != len(request.tools):
            raise InvalidValue("Each offered tool must have a distinct name.")
        data["tools"] = [
            {"name": tool.name, "input_schema": tool.input_schema.unpack()}
            for tool in request.tools
        ]
    return canonical_json(data)


def decode_message(request: ModelRequest, request_id: str, raw: str) -> ChatReply:
    message = decode_json(raw)
    if (
        not isinstance(message, dict)
        or message.get("type") != "message"
        or message.get("role") != "assistant"
    ):
        raise InvalidModelOutput("Expected an assistant Messages response.", raw)
    content, stop, model = message.get("content"), message.get("stop_reason"), message.get("model")
    if not isinstance(content, list) or stop not in ("end_turn", "tool_use", "stop_sequence"):
        raise InvalidModelOutput("The provider did not return a complete supported message.", raw)
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise InvalidModelOutput("Invalid reported model identifier.", raw)
    texts: list[str] = []
    calls: list[JsonObject] = []
    identifiers = set()
    for block in content:
        if not isinstance(block, dict):
            raise InvalidModelOutput("Invalid message content block.", raw)
        kind, text = block.get("type"), block.get("text")
        if kind == "text" and isinstance(text, str):
            texts.append(text)
        elif kind == "tool_use":
            name, key, arguments = block.get("name"), block.get("id"), block.get("input")
            if (
                not isinstance(name, str)
                or not isinstance(key, str)
                or not key
                or key in identifiers
                or not isinstance(arguments, dict)
            ):
                raise InvalidModelOutput("Invalid proposed Messages tool call.", raw)
            checked = tool_arguments(request.tools, name, canonical_json(arguments).decode())
            calls.append(JsonObject({"id": key, "name": name, "arguments": checked.unpack()}))
            identifiers.add(key)
        else:
            raise InvalidModelOutput("Unsupported message content block.", raw)
    if bool(calls) != (stop == "tool_use"):
        raise InvalidModelOutput("The message stop reason does not agree with its tools.", raw)
    result = "".join(texts)
    validate_output(result, request.output_schema)
    usage = message.get("usage", {})
    if not isinstance(usage, dict):
        raise InvalidModelOutput("Invalid Messages usage.", raw)
    cached = sum(
        reported_tokens(usage.get(key), raw).count or 0
        for key in ("cache_creation_input_tokens", "cache_read_input_tokens")
    )
    prompt = reported_tokens(usage.get("input_tokens"), raw)
    if cached and prompt.count is not None:
        prompt = TokenUsage(basis="actual", count=prompt.count + cached)
    return ChatReply(
        ModelChunk(
            request_id=request_id, sequence=0, text=result, tool_calls=tuple(calls), final=True
        ),
        model,
        str(stop),
        prompt,
        reported_tokens(usage.get("output_tokens"), raw),
        unpriced_usage=bool(cached),
    )


class MessageStream:
    """Reconstruct the numbered content blocks and validate the terminal assistant message."""

    def __init__(self) -> None:
        self.text = ""
        self.emitted = 0
        self.message: dict[str, JsonValue] | None = None
        self.blocks: list[JsonValue] = []
        self.active: dict[str, JsonValue] | None = None
        self.arguments = ""
        self.stopping = False
        self.done = False

    def receive(self, raw: str, attempt: StreamAttempt) -> str:
        attempt.checked(raw)
        event = decode_json(raw)
        if not isinstance(event, dict) or self.done:
            raise InvalidModelOutput("Unexpected Messages stream event.", raw)
        kind = event.get("type")
        if kind == "ping":
            return ""
        if kind == "message_start" and self.message is None:
            start = event.get("message")
            if (
                not isinstance(start, dict)
                or start.get("type") != "message"
                or start.get("role") != "assistant"
                or start.get("content") != []
                or start.get("stop_reason") is not None
            ):
                raise InvalidModelOutput("Invalid Messages stream start.", raw)
            self.message = dict(start)
            return ""
        if self.message is None:
            raise InvalidModelOutput("Missing Messages stream start.", raw)
        if kind == "message_stop" and self.stopping:
            self.done = True
            return ""
        if self.stopping:
            raise InvalidModelOutput("Unexpected event after the message stop reason.", raw)
        if kind == "message_delta" and self.active is None:
            delta, usage = event.get("delta"), event.get("usage")
            initial = self.message.get("usage", {})
            if (
                not isinstance(delta, dict)
                or not isinstance(initial, dict)
                or (usage is not None and not isinstance(usage, dict))
            ):
                raise InvalidModelOutput("Invalid terminal Messages update.", raw)
            self.message["stop_reason"] = delta.get("stop_reason")
            combined = dict(initial)
            # Output usage on start describes an unfinished response. Only the terminal cumulative
            # value is actual for the whole call.
            combined.pop("output_tokens", None)
            if isinstance(usage, dict):
                combined.update(usage)
            self.message["usage"] = combined
            self.stopping = True
            return ""
        if type(event.get("index")) is not int or event["index"] != len(self.blocks):
            raise InvalidModelOutput("Unexpected Messages content index.", raw)
        if kind == "content_block_start" and self.active is None:
            block = event.get("content_block")
            if not isinstance(block, dict):
                raise InvalidModelOutput("Invalid Messages content start.", raw)
            self.active = dict(block)
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                return self._emit(str(block["text"]), attempt)
            if block.get("type") == "tool_use" and block.get("input") == {}:
                self.arguments = ""
                return ""
            raise InvalidModelOutput("Unsupported streamed content block.", raw)
        if self.active is None:
            raise InvalidModelOutput("Missing active Messages block.", raw)
        if kind == "content_block_stop":
            if self.active.get("type") == "tool_use" and self.arguments:
                self.active["input"] = decode_json(self.arguments)
            self.blocks.append(self.active)
            self.active = None
            return ""
        delta = event.get("delta")
        if kind == "content_block_delta" and isinstance(delta, dict):
            piece = delta.get("text")
            if (
                self.active.get("type") == "text"
                and delta.get("type") == "text_delta"
                and isinstance(piece, str)
            ):
                self.active["text"] = str(self.active["text"]) + piece
                return self._emit(piece, attempt)
            piece = delta.get("partial_json")
            if (
                self.active.get("type") == "tool_use"
                and delta.get("type") == "input_json_delta"
                and isinstance(piece, str)
            ):
                self.arguments += piece
                attempt.checked_text(self.arguments)
                return ""
        raise InvalidModelOutput("Unexpected Messages content update.", raw)

    def _emit(self, part: str, attempt: StreamAttempt) -> str:
        remaining = self.text[self.emitted :] + part
        length = attempt.safe_prefix(remaining)
        self.text += part
        self.emitted += length
        return remaining[:length]

    def result(self, request: ModelRequest, request_id: str) -> ChatReply:
        if not self.done or self.message is None:
            raise DeliveryFailed("The provider stream ended without a completed message.")
        self.message["content"] = self.blocks
        return decode_message(request, request_id, canonical_json(self.message).decode())


class AnthropicProvider(HTTPModelProvider):
    """Use the configured Messages protocol on the existing governed HTTP transport."""

    name = "anthropic"
    _decode = staticmethod(decode_message)
    _new_stream = staticmethod(MessageStream)

    def __init__(
        self,
        model: str,
        transport: ProviderPost,
        clock: Clock,
        prices: PriceTable,
        options: MessagesOptions,
        *,
        tokenizer: Tokenizer | None = None,
        features: ModelFeatures | None = None,
    ) -> None:
        super().__init__(model, transport, clock, prices, tokenizer=tokenizer, features=features)
        self.options = options
        self.messages_version = options.protocol_version

    def _input(self, request: ModelRequest) -> bytes:
        return messages_request(request, self.options.max_tokens)
