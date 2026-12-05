"""Translate Ollama chat messages in an offline process. No SDK HTTP client is constructed."""

import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from importlib import import_module
from typing import Any

from eaief.kernel.canonical import canonical_json


def _network_event(event: str) -> bool:
    return event.startswith(
        (
            "socket.getaddr",
            "socket.gethostby",
            "socket.getnameinfo",
            "socket.connect",
            "socket.sendto",
            "socket.sendmsg",
        )
    )


def _translate(config: Any, command: dict[str, Any]) -> dict[str, Any]:
    data = command["data"]
    if command["operation"] == "request":
        options = {key: data[key] for key in ("stream", "tools", "response_format") if key in data}
        mapped = config.map_openai_params(options, {}, data["model"], False)
        wire = config.transform_request(data["model"], data["messages"], mapped, {}, {})
        return {"value": wire}
    if command["operation"] != "frame":
        raise ValueError("Unknown translation operation.")
    parser = config.get_model_response_iterator(iter(()), sync_stream=True)
    previous = command["state"]
    if previous:
        (
            parser.started_reasoning_content,
            parser.finished_reasoning_content,
            parser.seen_tool_calls,
            parser._next_tool_call_index,
        ) = previous
    message = data["message"]
    # The SDK mutates native tool dictionaries, including explicit provider call IDs.
    reported_tools = [
        (tool.get("id"), tool["function"]["name"], canonical_json(tool["function"]["arguments"]))
        for tool in message.get("tool_calls", [])
    ]
    if message.get("tool_calls") == []:
        # The upstream parser treats the presence of an empty array as a tool finish reason.
        data = data | {
            "message": {key: value for key, value in message.items() if key != "tool_calls"}
        }
    chunk = parser.chunk_parser(data).model_dump(mode="json", exclude_none=True)
    # Ollama supplies no completion ID or creation epoch in the SDK's representation.
    chunk.pop("id", None)
    chunk.pop("created", None)
    choice = chunk["choices"][0]
    if not data["done"]:
        choice.pop("finish_reason", None)
    delta = choice["delta"]
    if (delta.get("content") or "") != data["message"].get("content", ""):
        raise ValueError("The translator rewrote visible content.")
    for reported, tool in zip(reported_tools, delta.get("tool_calls", []), strict=True):
        identifier, name, arguments = reported
        translated = tool["function"]
        if (
            translated["name"] != name
            or canonical_json(json.loads(translated["arguments"])) != arguments
        ):
            raise ValueError("The translator changed a native tool proposal.")
        tool["id"] = identifier if identifier is not None else f"call-{tool['index']}"
    state = [
        parser.started_reasoning_content,
        parser.finished_reasoning_content,
        parser.seen_tool_calls,
        parser._next_tool_call_index,
    ]
    return {"value": chunk, "state": state}


def main() -> int:
    attempted = False

    def offline(event: str, args: tuple[object, ...]) -> None:
        nonlocal attempted
        if _network_event(event):
            attempted = True
            raise PermissionError("The local translator cannot use the network.")

    sys.addaudithook(offline)
    sys.dont_write_bytecode = True
    serving = sys.argv[1:] == ["--serve"]
    with open(os.devnull, "w", encoding="utf-8") as discard:
        with redirect_stdout(discard), redirect_stderr(discard):
            sdk: Any = import_module("litellm")
            sdk.telemetry = False
            sdk.num_retries = 0
            sdk.cache = None
            sdk.callbacks = []
            sdk.input_callback = []
            sdk.success_callback = []
            sdk.failure_callback = []
            sdk._async_success_callback = []
            sdk._async_failure_callback = []
            config = import_module("litellm.llms.ollama.chat.transformation").OllamaChatConfig()
        if attempted:
            return 1
        if serving:
            sys.stdout.buffer.write(b"ready\n")
            sys.stdout.buffer.flush()
        for line in sys.stdin.buffer:
            with redirect_stdout(discard), redirect_stderr(discard):
                try:
                    result = _translate(config, json.loads(line))
                    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode(
                        "utf-8"
                    )
                except Exception:
                    # SDK exceptions can contain arbitrary provider text. Keep the channel typed.
                    encoded = b'{"error":true}'
            if attempted:
                return 1
            sys.stdout.buffer.write(encoded + b"\n")
            sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
