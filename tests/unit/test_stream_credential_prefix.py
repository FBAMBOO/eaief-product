"""Constructed stream deltas at the shared credential check and both decoder boundaries."""

import json

import pytest

from eaief.adapters.models._transport import StreamAttempt
from eaief.adapters.models.anthropic import MessageStream
from eaief.adapters.models.streaming import ChatStream
from eaief.kernel.errors import DeliveryFailed
from tests.contract.test_model_observation_recovery import request
from tests.providers.messages import EVENTS
from tests.unit.test_model_stream_events import item

pytestmark = [pytest.mark.ac("WP08-A3", "WP08-A6"), pytest.mark.case("stream-credential-prefix")]

MESSAGE_FRAMES = [part.split(b"data: ")[1].decode() for part in EVENTS if part]
ORIGINAL = (
    "def f():\n    return ",
    "'a",
    r"\n",
    "b'",
    " # more text",
    " and a long remainder of the reply",
    " ... the end",
)
# The integer is the exact number of source characters that must remain undelivered.
HEALTHY = {
    "original": [(part, 0) for part in ORIGINAL],
    "newline": [("Line " + "\\", 1), ("n", 0)],
    "quote": [("Quote " + "\\", 1), ('"', 0)],
    "backslash": [("Path " + "\\", 1), ("\\", 2), (" folder", 0)],
    "regular-expression": [(r"Pattern \d+", 0), (r"\s", 0), ("item", 0)],
    "latex": [(r"Use \frac", 0), ("{a}", 0), (r"{b}\,", 0)],
    "json-text": [('{"note":', 0), (r'"See \"sample\"', 0), ('"}', 0)],
    "shared-prefix": [("A pri", 3), ("\\", 4), ("n", 0), (" and priv", 4)],
    "unicode": [(r"A \u0070riv", 9), (r"\u00", 13), ("6e", 0)],
    "incompatible-digit": [("A pri", 3), (r"\u006", 5), ("5", 0)],
    "nested-partial": [(r"A pri\u00\u00", 11), ("37", 13), ("1", 0)],
}


def start(decoder, attempt):
    parsed = decoder()
    if decoder is MessageStream:
        for raw in MESSAGE_FRAMES[:2]:
            assert parsed.receive(raw, attempt) == ""
    return parsed


def delta(parsed, text):
    if isinstance(parsed, ChatStream):
        return json.dumps(item({"content": text}))
    return json.dumps(
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}
    )


def finish(parsed, attempt):
    if isinstance(parsed, ChatStream):
        frames = (json.dumps(item(finish="stop")), "[DONE]")
    else:
        frames = MESSAGE_FRAMES[-3:]
    for raw in frames:
        assert parsed.receive(raw, attempt) == ""
    result = parsed.result(request(stream=True), "case").chunk
    attempt.checked_text(result.text)
    assert result.final
    return result.text


def spellings(form):
    if form == "literal":
        yield "pin/id"
        return
    first = {
        "unicode": r"\u0070\u0069\u006e\u002f\u0069\u0064",
        "slash": r"pin\/id",
        "mixed": r"p\u0069n\/id",
    }[form]
    for depth in range(1, 9):
        if form == "slash":
            yield first.replace("\\", "\\" * (2 ** (depth - 1)))
        else:
            # Encode the escape introducers themselves, retaining mixed depths within a field.
            yield first.replace("\\", "\\" + "u005c" * (depth - 1))


@pytest.mark.parametrize("decoder", [ChatStream, MessageStream])
@pytest.mark.parametrize("case", HEALTHY)
def test_healthy_fragments_release_at_the_first_decidable_frame(decoder, case):
    attempt = StreamAttempt(None, None, b"private-label")
    parsed = start(decoder, attempt)
    received = released = ""
    for part, pending in HEALTHY[case]:
        received += part
        fragment = parsed.receive(delta(parsed, part), attempt)
        boundary = len(received) - pending
        assert fragment == received[len(released) : boundary]
        released += fragment
        assert parsed.text[parsed.emitted :] == received[boundary:]
    complete = finish(parsed, attempt)
    assert complete == received
    assert released + complete[parsed.emitted :] == received


@pytest.mark.parametrize("form", ["literal", "unicode", "slash", "mixed"])
def test_every_split_holds_the_original_spelling_until_inspection_refuses_it(form):
    attempt = StreamAttempt(None, None, b"pin/id")
    for spelling in spellings(form):
        for split in range(1, len(spelling)):
            assert attempt.safe_prefix("Safe. " + spelling[:split]) == len("Safe. ")
        with pytest.raises(DeliveryFailed):
            attempt.safe_prefix(spelling)


@pytest.mark.parametrize("decoder", [ChatStream, MessageStream])
@pytest.mark.parametrize("form", ["literal", "unicode", "slash", "mixed"])
def test_both_decoders_withhold_each_split_before_the_caller_receives_it(decoder, form):
    attempt = StreamAttempt(None, None, b"pin/id")
    for spelling in spellings(form):
        for split in range(len(spelling) + 1):
            parsed = start(decoder, attempt)
            assert parsed.receive(delta(parsed, "Safe. "), attempt) == "Safe. "
            with pytest.raises(DeliveryFailed):
                for part in (spelling[:split], spelling[split:]):
                    assert parsed.receive(delta(parsed, part), attempt) == ""
            assert parsed.text[: parsed.emitted] == "Safe. "
            assert not parsed.done


def test_successive_fragments_with_different_escape_depths_keep_their_source_offsets():
    spelling = r"\u005Cu0070\u0069n\\/\u005cu0069d"
    attempt = StreamAttempt(None, None, b"pin/id")
    pending = ""
    for char in spelling[:-1]:
        pending += char
        assert attempt.safe_prefix(pending) == 0
    with pytest.raises(DeliveryFailed):
        attempt.safe_prefix(pending + spelling[-1])

    quoted = StreamAttempt(None, None, b'pin"\\id')
    spelling = r"pin\"\\id"
    for offset in range(1, len(spelling)):
        assert quoted.safe_prefix(spelling[:offset]) == 0
    with pytest.raises(DeliveryFailed):
        quoted.safe_prefix(spelling)


def test_eight_unescaping_rounds_clear_a_harmless_spelling_and_the_ninth_withholds():
    attempt = StreamAttempt(None, None, b"private-label")
    at_limit = "\\" + "u005c" * 7 + "u0062"
    assert attempt.safe_prefix(at_limit) == len(at_limit)
    with pytest.raises(DeliveryFailed):
        attempt.safe_prefix(r"\u005c" + at_limit[1:])
