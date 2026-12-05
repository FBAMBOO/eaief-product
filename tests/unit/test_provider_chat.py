"""Replay constructed vendor examples and keep raw output separate from released data."""

import copy
import json
from pathlib import Path

import pytest

from eaief.adapters.models.openai import chat_request, decode_chat
from eaief.adapters.models.scripted import ScriptedExchanges, ScriptRevision
from eaief.adapters.models.validation import InvalidModelOutput
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.model import Capability, ModelRequest

pytestmark = [pytest.mark.ac("WP08-A3"), pytest.mark.case("chat-exchange")]
FILES = Path(__file__).resolve().parents[1] / "providers/exchanges"
EXCHANGE = json.loads((FILES / "openai-chat.json").read_bytes())
SCHEMA = {
    "type": "object",
    "properties": {"count": {"type": "integer"}},
    "required": ["count"],
    "additionalProperties": False,
}


def request(**overrides):
    return ModelRequest.model_validate_json(json.dumps(EXCHANGE["request"] | overrides))


def response(**changes):
    return json.dumps(EXCHANGE["response"] | changes)


def test_request_and_response_keep_wire_identity_and_actual_usage():
    r = request()
    assert json.loads(chat_request(r)) == EXCHANGE["request"]
    stream = json.loads((FILES / "openai-stream.json").read_bytes())
    assert json.loads(chat_request(request(stream=True))) == stream["request"]
    reply = decode_chat(r, "logical-call", response())
    assert (reply.chunk.request_id, reply.chunk.text, reply.chunk.final, reply.trust) == (
        "logical-call",
        "Four cases.",
        True,
        "untrusted",
    )
    assert reply.reported_model == EXCHANGE["response"]["model"] != r.model
    assert reply.prompt_tokens.basis == reply.completion_tokens.basis == "actual"
    assert (reply.prompt_tokens.count, reply.completion_tokens.count) == (10, 3)
    unknown = decode_chat(r, "logical-call", response(usage=None, model=None))
    assert (
        unknown.reported_model is None
        and unknown.completion_tokens.count is None
        and unknown.prompt_tokens.basis == "unknown"
    )
    assert reply.chunk.text not in repr(reply)
    with pytest.raises(InvalidValue):
        chat_request(request(messages=[{"role": "tool", "content": "Which invocation?"}]))


def test_structured_output_keeps_exact_received_text_and_withholds_invalid_value():
    r = request(output_schema=SCHEMA)
    assert json.loads(chat_request(r))["response_format"]["json_schema"]["schema"] == SCHEMA
    choice = copy.deepcopy(EXCHANGE["response"]["choices"][0])
    for text in [' { "count": 4 }\n', '{"count":"4"}', ' { "count": 4 }\n']:
        choice["message"]["content"] = text
        raw = response(choices=[choice])
        if '"4"' in text:
            with pytest.raises(InvalidModelOutput) as failure:
                decode_chat(r, "one", raw)
            assert failure.value.raw_output == text and text not in str(failure.value)
        else:
            assert decode_chat(r, "one", raw).chunk.text == text


def test_tools_are_only_offered_validated_data(revisions):
    tool = Capability.model_validate_json(
        json.dumps(
            revisions("cap")
            | dict(
                name="count_files",
                input_schema=SCHEMA,
                output_schema={},
                effect="read",
                permissions=[],
                cost_unit="call",
                supports_idempotency=True,
            )
        )
    )
    r = request(tools=[tool.model_dump(mode="json")])
    good = ' { "count": 4 } '
    assert json.loads(chat_request(r))["tools"] == [
        {"type": "function", "function": {"name": "count_files", "parameters": SCHEMA}}
    ]
    with pytest.raises(InvalidValue):
        chat_request(request(tools=[tool.model_dump(mode="json")] * 2))
    for name, arguments in [
        ("count_files", good),
        ("missing_tool", good),
        ("count_files", '{"count":"4"}'),
        ("count_files", good),
    ]:
        call = {
            "id": "tool-call",
            "type": "function",
            "function": {"name": name, "arguments": arguments},
        }
        choice = {
            "index": 0,
            "message": {"role": "assistant", "content": None, "tool_calls": [call]},
            "finish_reason": "tool_calls",
        }
        raw = response(choices=[choice])
        if name == "count_files" and arguments == good:
            reply = decode_chat(r, "one", raw)
            assert [c.unpack() for c in reply.chunk.tool_calls] == [
                {"id": "tool-call", "name": "count_files", "arguments": {"count": 4}}
            ]
            assert reply.chunk.text == ""
        else:
            with pytest.raises(InvalidModelOutput) as failure:
                decode_chat(r, "one", raw)
            assert failure.value.raw_output == arguments


@pytest.mark.parametrize(
    "changed",
    [
        {"object": "wrong"},
        {"choices": []},
        {"choices": [False]},
        {"choices": [{"index": True, "message": {"role": "assistant"}}]},
        {"choices": [{"index": 0, "message": {"role": "user"}, "finish_reason": "stop"}]},
        {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "refusal": "A refusal."},
                    "finish_reason": "stop",
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "partial"},
                    "finish_reason": "length",
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": None},
                    "finish_reason": "stop",
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "tool_calls": "bad"},
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "tool_calls": [{"type": "invalid"}]},
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "tool_calls": [{"type": "function"}]},
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "tool_calls": [{"id": "i", "type": "function", "function": {}}],
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "tool_calls": []},
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {"model": " "},
        {"usage": False},
        {"usage": {"completion_tokens": True}},
    ],
)
def test_invalid_wire_shape_preserves_raw_and_still_accepts_positive(changed):
    raw = response(**changed)
    with pytest.raises(InvalidModelOutput) as error:
        decode_chat(request(), "one", raw)
    assert error.value.raw_output == raw and raw not in repr(error.value)
    assert decode_chat(request(), "one", response()).chunk.text == "Four cases."


def test_script_selects_exact_request_and_preserves_the_version():
    r = request()
    row = {
        "request": EXCHANGE["request"],
        "steps": [{"text": "First part."}, {"text": "Second part."}],
    }

    def script(rows):
        return ScriptRevision.model_validate_json(json.dumps({"revision": 3, "exchanges": rows}))

    index = ScriptedExchanges(script([row]))
    for candidate in [
        r,
        request(stream=True),
        request(messages=[{"role": "user", "content": "different"}]),
        r,
    ]:
        if candidate == r:
            assert [s.unpack() for s in index.match(candidate)] == row[
                "steps"
            ] and index.revision == 3
        else:
            with pytest.raises(InvalidValue):
                index.match(candidate)
    with pytest.raises(ConfigurationError):
        ScriptedExchanges(script([row, row]))
    with pytest.raises(InvalidValue):
        script([{"request": EXCHANGE["request"], "steps": []}])
