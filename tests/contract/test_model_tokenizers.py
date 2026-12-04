import subprocess
import sys

import pytest

from eaief.adapters.models.tokenizers import UnknownTokenizer, Utf8ByteBound
from eaief.kernel.errors import InvalidValue
from eaief.model import TokenUsage
from eaief.ports.testing import TokenizerExample, tokenizer_kit
from tests.storage.examples import context

pytestmark = pytest.mark.contract
TEXT = "Café 📚."
ESTIMATE = TokenUsage(basis="estimated", count=11, estimator="utf8-byte-bound")
KNOWN = TokenizerExample(TEXT, ESTIMATE, 8, "Café ")
UNKNOWN = TokenizerExample(TEXT, TokenUsage(basis="unknown", count=None), 8, None)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tokenizer", "example"), [(Utf8ByteBound(), KNOWN), (UnknownTokenizer(), UNKNOWN)]
)
async def test_local_tokenizer_conformance(tokenizer, example):
    await tokenizer_kit.check_behaviour(tokenizer, context(), example)


@pytest.mark.anyio
async def test_every_utf8_boundary_preserves_the_exact_prefix():
    adapter = Utf8ByteBound()
    ctx = context()
    # One- to four-byte scalars, CRLF and a decomposed accent must remain verbatim.
    text = "A\r\ne\u0301 € 📚"
    prefixes = [text[:end] for end in range(len(text) + 1)]
    for budget in range(len(text.encode("utf-8")) + 2):
        expected = max((p for p in prefixes if len(p.encode("utf-8")) <= budget), key=len)
        delivered = await adapter.truncate(ctx, text, budget)
        assert delivered == expected
        assert await adapter.count(ctx, delivered) == TokenUsage(
            basis="estimated", count=len(expected.encode("utf-8")), estimator="utf8-byte-bound"
        )


@pytest.mark.anyio
async def test_invalid_unicode_is_refused_without_exposing_input():
    adapter = Utf8ByteBound()
    ctx = context()
    invalid = "private fixture\ud800"
    for operation in (adapter.count(ctx, invalid), adapter.truncate(ctx, invalid, 1)):
        with pytest.raises(InvalidValue) as caught:
            await operation
        assert "private fixture" not in repr(caught.value)
        assert caught.value.__context__ is None
    assert await adapter.count(ctx, TEXT) == ESTIMATE


@pytest.mark.anyio
@pytest.mark.parametrize("adapter", [Utf8ByteBound(), UnknownTokenizer()])
async def test_invalid_budgets_and_empty_input(adapter):
    ctx = context()
    for budget in (-1, True, 1.5):
        with pytest.raises(InvalidValue):
            await adapter.truncate(ctx, TEXT, budget)
    assert await adapter.truncate(ctx, "", 7) == ""
    assert await adapter.truncate(ctx, TEXT, 0) == ""
    count = await adapter.count(ctx, "")
    assert (count.basis, count.count) == (
        ("estimated", 0) if isinstance(adapter, Utf8ByteBound) else ("unknown", None)
    )


def test_historical_counts_keep_their_wire_shape_and_estimates_name_their_source():
    for legacy in (
        b'{"basis":"estimated","count":3}',
        b'{"basis":"actual","count":0}',
        b'{"basis":"unknown","count":null}',
    ):
        assert TokenUsage.model_validate_json(legacy).model_dump_json().encode() == legacy
    assert TokenUsage.model_validate_json(ESTIMATE.model_dump_json()) == ESTIMATE
    for bad in (
        {"basis": "unknown", "count": 0},
        {"basis": "estimated", "count": None},
        {"basis": "actual", "count": 3, "estimator": "utf8-byte-bound"},
        {"basis": "unknown", "count": None, "estimator": "utf8-byte-bound"},
    ):
        with pytest.raises(InvalidValue):
            TokenUsage(**bad)


@pytest.mark.anyio
async def test_kit_rejects_an_estimate_labelled_actual_and_accepts_the_control():
    class Mislabelled(Utf8ByteBound):
        async def count(self, context, text):
            estimate = await super().count(context, text)
            return TokenUsage(basis="actual", count=estimate.count)

    ctx = context()
    with pytest.raises(InvalidValue, match="basis or estimator"):
        await tokenizer_kit.check_behaviour(Mislabelled(), ctx, KNOWN)
    await tokenizer_kit.check_behaviour(Utf8ByteBound(), ctx, KNOWN)


@pytest.mark.anyio
async def test_kit_checks_delivered_text_separately_from_the_raw_measurement():
    class DropsLast(Utf8ByteBound):
        async def truncate(self, context, text, maximum):
            return (await super().truncate(context, text, maximum))[:-1]

    wrong = DropsLast()
    ctx = context()
    assert await wrong.count(ctx, TEXT) == ESTIMATE
    with pytest.raises(InvalidValue, match="delivered prefix"):
        await tokenizer_kit.check_behaviour(wrong, ctx, KNOWN)
    assert await Utf8ByteBound().truncate(ctx, TEXT, 8) == "Café "


def test_cold_tokenizer_import_and_first_use_need_no_network():
    program = """
import asyncio, sys
attempts = []
def offline(event, args):
    if event in ("socket.connect", "socket.sendto") or event.startswith("socket.get"):
        attempts.append(event)
        raise AssertionError(event)
async def use():
    # The event loop owns a wake-up socket on Windows. Start guarding before the first EAIEF import.
    sys.addaudithook(offline)
    assert "eaief" not in sys.modules
    from eaief.adapters.models.tokenizers import UnknownTokenizer, Utf8ByteBound
    from eaief.kernel.context import ControlMode, RequestContext
    ctx = RequestContext("workshop", "reader", frozenset(), {}, "count", "request", "trace",
                         ControlMode.EAIEF_CONTROLLED)
    assert (await Utf8ByteBound().count(ctx, "first use")).count == 9
    assert await Utf8ByteBound().truncate(ctx, "first use", 5) == "first"
    assert (await UnknownTokenizer().count(ctx, "first use")).count is None
asyncio.run(use())
assert attempts == []
"""
    subprocess.run([sys.executable, "-I", "-c", program], check=True)
