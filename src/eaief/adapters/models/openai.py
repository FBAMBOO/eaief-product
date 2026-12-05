"""Translate the OpenAI-compatible Chat Completions wire format at the adapter boundary."""

from dataclasses import dataclass, field

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import JsonObject, ModelChunk, ModelRequest, TokenUsage

from .validation import InvalidModelOutput, decode_json, tool_arguments, validate_output


def chat_request(request: ModelRequest) -> bytes:
    """Encode the configured model and the caller's exact messages, schemas and offered tools."""
    if any(message.role == "tool" for message in request.messages):
        raise InvalidValue("An OpenAI tool-result message requires a tool-call identifier.")
    data: dict[str, JsonValue] = {
        "model": request.model,
        "messages": [message.model_dump(mode="json") for message in request.messages],
    }
    if request.tools:
        if len({tool.name for tool in request.tools}) != len(request.tools):
            raise InvalidValue("Each offered tool must have a distinct name.")
        data["tools"] = [
            {
                "type": "function",
                "function": {"name": tool.name, "parameters": tool.input_schema.unpack()},
            }
            for tool in request.tools
        ]
    if request.output_schema is not None:
        data["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "result", "schema": request.output_schema.unpack()},
        }
    if request.stream:
        data.update(stream=True, stream_options={"include_usage": True})
    return canonical_json(data)


@dataclass(frozen=True, slots=True)
class ChatReply:
    """The validated final content stays untrusted. The provider's identity and counts stay separate."""

    chunk: ModelChunk = field(repr=False)
    reported_model: str | None
    finish_reason: str
    prompt_tokens: TokenUsage
    completion_tokens: TokenUsage
    unpriced_usage: bool = False
    trust: str = field(default="untrusted", init=False)


def reported_tokens(count: JsonValue, raw: str) -> TokenUsage:
    if count is None:
        return TokenUsage(basis="unknown", count=None)
    if type(count) is not int or count < 0:
        raise InvalidModelOutput("The provider supplied invalid completion usage.", raw)
    return TokenUsage(basis="actual", count=count)


def _calls(request: ModelRequest, values: JsonValue, raw: str) -> tuple[JsonObject, ...]:
    if not isinstance(values, list):
        raise InvalidModelOutput("The provider supplied invalid tool calls.", raw)
    calls = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, dict) or value.get("type") != "function":
            raise InvalidModelOutput("The provider supplied an unsupported tool call.", raw)
        key, function = value.get("id"), value.get("function")
        if not isinstance(key, str) or not key or key in seen or not isinstance(function, dict):
            raise InvalidModelOutput("The provider supplied an ambiguous tool call.", raw)
        name, arguments = function.get("name"), function.get("arguments")
        if not isinstance(name, str) or not isinstance(arguments, str):
            raise InvalidModelOutput("Tool arguments must arrive as JSON text.", raw)
        validated = tool_arguments(request.tools, name, arguments)
        calls.append(JsonObject({"id": key, "name": name, "arguments": validated.unpack()}))
        seen.add(key)
    return tuple(calls)


def decode_chat(request: ModelRequest, request_id: str, raw: str) -> ChatReply:
    """Interpret one complete response without repairing text, executing tools or contacting a provider."""
    data = decode_json(raw)
    if not isinstance(data, dict) or data.get("object") != "chat.completion":
        raise InvalidModelOutput("Expected a Chat Completions response.", raw)
    choices = data.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise InvalidModelOutput("Expected one completion choice.", raw)
    choice = choices[0]
    message, finish = choice.get("message"), choice.get("finish_reason")
    if (
        type(choice.get("index")) is not int
        or choice["index"] != 0
        or not isinstance(message, dict)
        or message.get("role") != "assistant"
    ):
        raise InvalidModelOutput("Expected the requested assistant choice.", raw)
    if message.get("refusal") is not None or finish not in ("stop", "tool_calls"):
        raise InvalidModelOutput("The provider did not return a complete supported result.", raw)
    calls = _calls(request, message.get("tool_calls", []), raw)
    if (finish == "tool_calls") != bool(calls):
        raise InvalidModelOutput("The finish reason does not agree with the tool calls.", raw)
    text = message.get("content")
    if text is None and calls:
        text = ""
    if not isinstance(text, str):
        raise InvalidModelOutput("The assistant content must be text.", raw)
    validate_output(text, request.output_schema)
    model, usage = data.get("model"), data.get("usage")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise InvalidModelOutput("Invalid reported model identifier.", raw)
    if usage is None:
        usage = {}
    if not isinstance(usage, dict):
        raise InvalidModelOutput("Invalid provider usage.", raw)
    return ChatReply(
        ModelChunk(request_id=request_id, sequence=0, text=text, tool_calls=calls, final=True),
        model,
        str(finish),
        reported_tokens(usage.get("prompt_tokens"), raw),
        reported_tokens(usage.get("completion_tokens"), raw),
    )
