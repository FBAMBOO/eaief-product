"""Constructed response envelopes for credential-inspection controls. All labels are synthetic."""

import json
from copy import deepcopy

from eaief.kernel.canonical import canonical_json
from tests.contract.test_model_streaming import Exchange, event
from tests.providers import messages, ollama


def documents(label, literal):
    # Standard JSON quoting gives this ordinary label a different wire spelling.
    field = canonical_json({"function": {"name": label, "arguments": {"note": label}}})
    repeated = b'{"tool":' + field + b',"tool":{}}'
    return {
        "literal": canonical_json({"note": literal}),
        "quoted": field,
        "truncated": field[:-1],
        "trailing": field + b" residual",
        "repeated": repeated,
        "constant": b'{"tool":' + field + b',"index":NaN}',
        "invalid-utf8": field + b"\xff",
        "utf16": field.decode().encode("utf-16"),
        "harmless-truncated": rb'{"note":"Workshop \"sample\""',
        "harmless-invalid": b'{"note":"Workshop sample"}',
    }


def framed(raw, name, kind):
    if kind != "stream":
        return Exchange(parts=(raw,), media="application/json")
    if name == "litellm":
        return Exchange(parts=(raw + b"\n",), media="application/x-ndjson")
    return Exchange(parts=(b"data: " + raw + b"\n\n",))


def text_fragments(name, pieces):
    if name == "openai-compatible":
        return Exchange(parts=tuple(event({"content": part}) for part in pieces))
    if name == "litellm":
        frames = []
        for part in pieces:
            frame = deepcopy(ollama.STREAM["response"][0])
            frame["message"]["content"] = part
            frames.append(canonical_json(frame) + b"\n")
        return Exchange(parts=tuple(frames), media="application/x-ndjson")
    start = b"\n\n".join(messages.EVENTS[:2]) + b"\n\n"
    deltas = (
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": part}}
        for part in pieces
    )
    return Exchange(
        parts=(start, *(b"data: " + canonical_json(delta) + b"\n\n" for delta in deltas))
    )


def split_label(label):
    """Split the ordinary JSON spelling of the label at its escape, as model text deltas."""
    value = json.dumps(label)[1:-1]
    boundary = value.index("\\") + 1
    return value[:boundary], value[boundary:]


def tool_reply(name, kind, field, label):
    """Put the label in a real protocol field; fragment only fields the protocol fragments."""
    tool_name = label if field == "name" else "count_cases"
    arguments = {"note": label if field == "arguments" else "Sample"}
    if name == "litellm":
        response = deepcopy(ollama.CHAT["response"])
        response["message"].update(
            content="", tool_calls=[{"function": {"name": tool_name, "arguments": arguments}}]
        )
        return framed(canonical_json(response), name, kind)
    if name == "anthropic":
        tool = {"type": "tool_use", "id": "proposal", "name": tool_name, "input": arguments}
        if kind == "completion":
            data = messages.MESSAGE["response"] | {"content": [tool], "stop_reason": "tool_use"}
            return framed(canonical_json(data), name, kind)
        first = {"type": "content_block_start", "index": 0, "content_block": tool | {"input": {}}}
        frames = [first]
        for piece in _argument_pieces(arguments, label):
            frames.append(
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": piece},
                }
            )
        return Exchange(
            parts=(
                messages.EVENTS[0] + b"\n\n",
                *(b"data: " + canonical_json(frame) + b"\n\n" for frame in frames),
            )
        )
    wire_arguments = json.dumps(arguments)
    function = {"name": tool_name, "arguments": wire_arguments}
    tool = {"type": "function", "id": "proposal", "function": function}
    if kind == "completion":
        message = {"role": "assistant", "content": "", "tool_calls": [tool]}
        choice = {"index": 0, "finish_reason": "tool_calls", "message": message}
        return framed(
            canonical_json({"object": "chat.completion", "choices": [choice]}), name, kind
        )
    first, second = split_label(label) if field == "name" else _argument_pieces(arguments, label)
    chunks = [
        {"index": 0, "type": "function", "id": "proposal", "function": {**function, field: first}},
        {"index": 0, "function": {field: second}},
    ]
    return Exchange(parts=tuple(event({"tool_calls": [chunk]}) for chunk in chunks))


def _argument_pieces(arguments, label):
    text = json.dumps(arguments)
    if arguments["note"] != label:
        return (text,)
    split = text.index("\\") + 1
    return text[:split], text[split:]
