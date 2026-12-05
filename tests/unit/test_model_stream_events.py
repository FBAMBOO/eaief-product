"""Constructed SSE framing and Chat Completions envelope controls."""

import json

import pytest

from eaief.adapters.models._transport import StreamAttempt
from eaief.adapters.models.streaming import ChatStream, event_data
from eaief.adapters.models.validation import InvalidModelOutput
from eaief.kernel.errors import DeliveryFailed
from tests.contract.test_model_observation_recovery import request

pytestmark = [pytest.mark.ac("WP08-A3", "WP08-A6"), pytest.mark.case("model-stream-events")]


@pytest.mark.anyio
@pytest.mark.parametrize("ending", [b"\r", b"\n", b"\r\n"])
async def test_event_boundaries_are_independent_of_http_reads(ending):
    async def bytes_of(parts):
        for byte in parts:
            yield bytes([byte]), bytes([byte])

    lines = ["\ufeff: local fixture", "event: delta", 'data: {"word":', 'data: "café"}', "", ""]
    raw = ending.join(line.encode() for line in lines)
    assert [v async for v in event_data(bytes_of(raw))] == ['{"word":\n"café"}']
    for invalid in (b"data: incomplete", b"data: pending\n", b"data: \xff\n\n"):
        with pytest.raises(DeliveryFailed):
            _ = [v async for v in event_data(bytes_of(invalid))]


def item(delta=None, finish=None, **changes):
    return (
        dict(
            object="chat.completion.chunk",
            id="case",
            model="fixture",
            choices=[dict(index=0, delta={} if delta is None else delta, finish_reason=finish)],
        )
        | changes
    )


@pytest.mark.parametrize(
    "replies",
    [
        [{"object": "unknown"}],
        [item(choices=[])],
        [item(choices=[{"index": True, "delta": {}}])],
        [item({"role": "user"})],
        [item({"refusal": "declined"})],
        [item({"content": 3})],
        [item(finish="length")],
        [item(), item(model="changed")],
        [item(), item(id="changed")],
        [item(finish="stop"), item()],
        [item(usage=[])],
        [item(usage={}), item(usage={})],
        [item({"tool_calls": {}})],
        [item({"tool_calls": [3]})],
        [item({"tool_calls": [{"index": -1}]})],
        [item({"tool_calls": [{"index": 0, "type": "other"}]})],
        [item({"tool_calls": [{"index": 0, "function": {"name": 1}}]})],
        [item({"tool_calls": [{"index": 0, "id": "one"}, {"index": 0, "id": "another"}]})],
        ["[DONE]", item()],
    ],
)
def test_unsupported_stream_events_stop_before_a_verdict(replies):
    attempt = StreamAttempt(None, None, None)
    parsed = ChatStream()
    with pytest.raises(InvalidModelOutput):
        for reply in replies:
            parsed.receive(reply if isinstance(reply, str) else json.dumps(reply), attempt)
    good = ChatStream()
    assert good.receive(json.dumps(item({"content": "supported"}, "stop")), attempt) == "supported"
    good.receive("[DONE]", attempt)
    assert good.result(request(stream=True), "case").chunk.text == "supported"


def test_an_unresolved_credential_prefix_can_finish_as_harmless_text():
    attempt = StreamAttempt(None, None, b"workshop-witness")
    parsed = ChatStream()
    assert (
        parsed.receive(json.dumps(item({"content": "ordinary work"}, "stop")), attempt)
        == "ordinary "
    )
    parsed.receive("[DONE]", attempt)
    assert parsed.text[parsed.emitted :] == "work"
    assert parsed.result(request(stream=True), "case").chunk.text == "ordinary work"


def test_fragment_verdict_and_observation_state_agree_with_completion():
    from eaief.kernel.errors import InvalidValue
    from eaief.model import ModelChunk
    from eaief.model.governance import ModelCallDetails

    chunk = dict(request_id="synthetic", sequence=0, text="fragment", final=False)
    with pytest.raises(InvalidValue):
        ModelChunk(**chunk, validation="validated")
    assert ModelChunk(**chunk, validation="unvalidated").final is False
    assert "validation" not in ModelChunk(**chunk).model_dump()
    unknown = {"count": None, "basis": "unknown"}
    call = dict(
        state="incomplete",
        adapter="fixture",
        adapter_version="sample",
        classification="public",
        prompt_tokens=unknown,
        completion_tokens=unknown,
        cost=dict(basis="unknown", amount=None, currency=None, effective=None),
        reported_model=None,
        finish_reason=None,
        attempts=(),
        tool_calls=(),
        elapsed_seconds=0.0,
    )
    with pytest.raises(InvalidValue):
        ModelCallDetails(**call, output_complete=True)
    assert ModelCallDetails(**call, output_complete=False).state == "incomplete"
    assert "output_complete" not in ModelCallDetails(**call).model_dump()


def test_credential_inspection_withholds_uncertain_input_and_releases_harmless_escaped_text():
    from eaief.adapters.models._transport import _contains_credential

    attempt = StreamAttempt(None, None, b"private-label")
    # Uncertainty itself withholds the entire document. This control contains only public text.
    public = {"note": 'Workshop "sample"'}
    complete = json.dumps(public).encode()
    assert not _contains_credential(complete, attempt.credential)
    assert _contains_credential(complete[:-1], attempt.credential)
    for encoding in ("utf-16", "utf-16-le", "utf-16-be", "utf-32"):
        assert _contains_credential(json.dumps(public).encode(encoding), attempt.credential)
    nested = "sample"
    for _ in range(11):
        nested = json.dumps(nested)
    assert _contains_credential(json.dumps(nested), attempt.credential)

    chunks = ChatStream()
    assert chunks.receive(json.dumps(item({"content": "A private"})), attempt) == "A "
    assert (
        chunks.receive(json.dumps(item({"content": r"\u006eote"}, "stop")), attempt)
        == r"private\u006eote"
    )
    chunks.receive("[DONE]", attempt)
    final = chunks.result(request(stream=True), "case")
    attempt.checked_text(final.chunk.text)
    assert final.chunk.text == r"A private\u006eote"
    assert final.chunk.text[chunks.emitted :] == ""
