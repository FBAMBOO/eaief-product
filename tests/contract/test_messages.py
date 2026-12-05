"""Run the Messages wire protocol, rejection controls and public kit at the installed boundary."""

import json
import logging
import os
from contextlib import asynccontextmanager
from functools import partial
from uuid import uuid4

import pytest
from pydantic import SecretStr

from eaief.adapters.models.anthropic import MessagesOptions, decode_message, messages_request
from eaief.adapters.models.retries import messages_retryable_status, retryable_status
from eaief.adapters.models.scripted import ScriptedExchanges
from eaief.adapters.models.validation import InvalidModelOutput
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    InvalidValue,
    ObservationUnconfirmed,
    PolicyDenied,
)
from eaief.model import ModelInputRecord, TokenUsage
from eaief.ports import transaction
from eaief.ports.testing import model_provider_kit
from tests.contract.test_embedding_observation_recovery import VECTORS, embedder
from tests.contract.test_model_observation_recovery import TEXT, Writes
from tests.contract.test_model_observation_recovery import request as model_request
from tests.contract.test_model_streaming import Exchange, cancel_stream, lookups, peer
from tests.contract.test_provider_deadlines import exercise_deadline
from tests.contract.test_provider_retries import Backoff, call, success
from tests.policy.examples import permit
from tests.providers import messages, ollama
from tests.providers.credentials import assert_redacted
from tests.security.test_provider_transport import Keys

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A1", "WP08-A2", "WP08-A3", "WP08-A4", "WP08-A5", "WP08-A6"),
    pytest.mark.case("messages-protocol"),
]
NAMES = ["anthropic"]
if os.environ.get("EAIEF_TEST_REQUIRE_LITELLM") == "1":
    NAMES.append("litellm")


EXTRA_NAMES = [pytest.param("anthropic", id=pytest.HIDDEN_PARAM), *NAMES[1:]]


def exchange(kind, name="anthropic"):
    if name == "litellm":
        return ollama.exchange(kind)
    if name != "anthropic":
        return success(kind)
    if kind == "stream":
        return Exchange(parts=(messages.FIRST, messages.REST))
    return Exchange(parts=(canonical_json(messages.MESSAGE["response"]),), media="application/json")


@pytest.mark.anyio
@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("kind", ["completion", "stream"])
async def test_confirmed_delivery_and_local_reconciliation(
    world, monkeypatch, name, kind, request, prepared_litellm
):
    keys, dest, writes = Keys(), world.target(prefix="dst"), Writes(monkeypatch)
    await world.install(permit("*"), destinations={dest.id: "public"})
    async with peer() as (url, received, connections, replies):
        model = messages.provider(world, dest, url, keys, name, prepared_litellm)
        dns = lookups(model, monkeypatch)
        req = model_request(stream=kind == "stream")
        row = (
            model_provider_kit.check_stream_confirmation
            if req.stream
            else model_provider_kit.check_completion_confirmation
        )
        for fault in (None, (2, "rollback"), (2, "unknown"), (2, "landed"), (1, "unknown"), None):
            writes.fault = fault
            ctx = world.request()
            before = len(received)
            sends = fault is None or fault[0] == 2
            if sends:
                replies.append(exchange(kind, name))
                await row(
                    model,
                    ctx,
                    req,
                    model.readback,
                    expected_text=TEXT,
                    acknowledged=fault is None,
                    landed=fault in (None, (2, "landed")),
                )
            else:
                with pytest.raises(ObservationUnconfirmed):
                    await call(model, ctx, kind, [])
            assert len(received) == len(connections) == len(dns) == before + int(sends)
            if sends:
                observed = await model.readback(ctx, writes.changes[-1][0].id)
                async with transaction(world.database.store, ctx, write=False) as unit:
                    inp = await (await unit.repository(ModelInputRecord)).get(observed.input_record)
                assert (
                    inp.observed_input == received[-1].decode()
                    and inp.direct.operation == "completion"
                )
                if observed.call.state == "completed":
                    assert observed.call.prompt_tokens == TokenUsage(count=10, basis="actual")
                    assert observed.call.completion_tokens == TokenUsage(count=3, basis="actual")
                    assert str(observed.call.cost.amount) == "0.00600000000000000130"
                    replay = ScriptedExchanges.replay(1, [(req, inp, observed)])
                    steps = await replay.steps_for(req, ctx, model.transport)
                    assert steps[0].unpack()["text"] == TEXT
            request.node.user_properties.extend(
                [
                    (
                        "raw",
                        json.dumps(
                            {"kind": kind, "fault": fault, "requests": len(received) - before}
                        ),
                    ),
                    (
                        "delivered",
                        json.dumps(
                            {
                                "final": fault is None,
                                "state": observed.call.state if sends else "no reservation",
                            }
                        ),
                    ),
                ]
            )


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["completion", "stream"])
@pytest.mark.parametrize("name", EXTRA_NAMES)
async def test_messages_each_timeout_and_healthy_control(
    world, monkeypatch, caplog, kind, request, name, prepared_litellm
):
    dest, keys, writes = world.target(prefix="dst"), Keys(), Writes(monkeypatch)
    await world.install(permit("*"), destinations={dest.id: "public"})
    for target in ("connect", "first_byte", "between_fragments", "total", None):
        raw, result = await exercise_deadline(
            world,
            monkeypatch,
            caplog,
            kind,
            target,
            dest,
            keys,
            writes,
            make_model=partial(messages.provider, name=name, converter=prepared_litellm),
            exchange=exchange(kind, name),
            first=ollama.LINES[0] if name == "litellm" else messages.FIRST,
        )
        request.node.user_properties.extend(
            [("raw", json.dumps(raw)), ("delivered", json.dumps(result))]
        )


@pytest.mark.anyio
@pytest.mark.parametrize("how", ["paused", "explicit", "caller"])
@pytest.mark.parametrize("name", EXTRA_NAMES)
async def test_messages_stream_cancellation(world, how, caplog, name, prepared_litellm):
    await cancel_stream(
        world,
        how,
        make_model=partial(messages.provider, name=name, converter=prepared_litellm),
        first_fragment=ollama.LINES[0] if name == "litellm" else messages.FIRST,
        media="application/x-ndjson" if name == "litellm" else "text/event-stream",
        caplog=caplog,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["completion", "stream"])
@pytest.mark.parametrize("name", EXTRA_NAMES)
async def test_messages_retry_and_no_replay_after_a_fragment(
    world, monkeypatch, caplog, kind, name, prepared_litellm
):
    keys, dest, backoff, writes = Keys(), world.target(prefix="dst"), Backoff(), Writes(monkeypatch)

    async def policy(allow):
        await world.install(
            permit("*" if allow else "observation.read"), destinations={dest.id: "public"}
        )

    async with peer() as (url, raw, connections, replies):
        model = messages.provider(world, dest, url, keys, name, prepared_litellm)
        model.transport.retries = backoff.policy()
        dns = lookups(model, monkeypatch)
        for allowed in (False, True):
            await policy(True)
            start = len(raw)
            backoff.during = None if allowed else partial(policy, False)
            body = canonical_json(
                {"error": {"type": "rate_limit_error", "message": keys.value.get_secret_value()}}
            )
            replies.append(
                Exchange(parts=(body,), status=503 if name == "litellm" else 429, retry_after="1")
            )
            ctx = world.request()
            delivered = []
            if allowed:
                replies.append(exchange(kind, name))
                await call(model, ctx, kind, delivered)
                assert delivered[-1][1]
            else:
                with pytest.raises(PolicyDenied):
                    await call(model, ctx, kind, delivered)
                assert not delivered
            assert len(raw) == len(dns) == len(connections) == start + 1 + int(allowed)
            await assert_redacted(keys, world, ctx, [r for r, _ in writes.changes], caplog, None)
        if kind == "stream":
            start = len(raw)
            replies.append(
                Exchange(parts=(ollama.LINES[0],), media="application/x-ndjson")
                if name == "litellm"
                else Exchange(parts=(messages.FIRST,))
            )
            delivered = []
            with pytest.raises(DeliveryFailed):
                await call(model, world.request(), kind, delivered)
            assert len(raw) == start + 1 and delivered == [("Four ", False)]


RATE_LIMIT = {"type": "rate_limit_error", "message": "Constructed rate limit."}
SPEND_LIMIT = RATE_LIMIT | {"details": {"error_code": "enforced_spend_limit_reached"}}


@pytest.mark.parametrize(
    ("classify", "body"),
    [
        pytest.param(
            messages_retryable_status,
            b'{"error":{"type":"rate_limit_error","type":"rate_limit_error"}}',
            id="messages-type",
        ),
        pytest.param(
            messages_retryable_status,
            b'{"error":{"type":"rate_limit_error","code":"rate_limit_exceeded","code":"rate_limit_exceeded"}}',
            id="messages-code",
        ),
        pytest.param(
            messages_retryable_status,
            b'{"error":{"type":"rate_limit_error","details":{},"details":{}}}',
            id="messages-details",
        ),
        pytest.param(
            messages_retryable_status,
            b'{"error":{"type":"rate_limit_error","details":{"note":1,"note":1}}}',
            id="inside-details",
        ),
        pytest.param(
            messages_retryable_status,
            b'{"error":{"type":"rate_limit_error"},"error":{"type":"rate_limit_error"}}',
            id="messages-error",
        ),
        pytest.param(
            retryable_status,
            b'{"error":{"code":"rate_limit_exceeded","code":"rate_limit_exceeded"}}',
            id="openai-code",
        ),
        pytest.param(
            retryable_status,
            b'{"error":{"code":"rate_limit_exceeded","notes":[{"label":"sample","label":"sample"}]}}',
            id="inside-array",
        ),
    ],
)
def test_429_rejects_repeated_members(classify, body):
    assert not classify(429, body)


@pytest.mark.parametrize("classify", [messages_retryable_status, retryable_status])
def test_429_requires_valid_utf8_json(classify):
    for raw in (
        b"\xff",
        b"{",
        b'{"error":{"type":"rate_limit_error","code":"rate_limit_exceeded","n":NaN}}',
    ):
        assert not classify(429, raw)


def test_credential_inspection_covers_all_json_pairs():
    from eaief.adapters.models._transport import _contains_credential

    # Test a search with harmless labels. Both values, keys and array elements are decoded.
    body = rb'{"tags":[{"na\u006de":"fi\u0072st","name":"la\u0073t"},"th\u0069rd"]}'
    for word in (b"first", b"last", b"third"):
        assert _contains_credential(body, word)
    assert _contains_credential(rb'{"na\u006de":"label"}', b"name")
    assert not _contains_credential(body, b"absent")


def test_explicit_messages_retry_classes():
    for code in (500, 502, 503, 504, 529):
        assert messages_retryable_status(code, b"")
    for code, data in ((401, b""), (400, b""), (429, b"invalid")):
        assert not messages_retryable_status(code, data)


@pytest.mark.parametrize(
    ("error", "retry"),
    [
        pytest.param(SPEND_LIMIT, False, id="documented-spend-limit"),
        pytest.param(
            RATE_LIMIT | {"details": {"error_code": "unknown"}}, False, id="unknown-detail"
        ),
        pytest.param(RATE_LIMIT | {"details": {"error_code": None}}, False, id="null-detail-code"),
        pytest.param(RATE_LIMIT | {"details": None}, False, id="null-details"),
        pytest.param(RATE_LIMIT | {"details": []}, False, id="array-details"),
        pytest.param(
            RATE_LIMIT | {"code": "enforced_spend_limit_reached"},
            False,
            id="unrecognised-top-level-code",
        ),
        pytest.param(RATE_LIMIT | {"code": None}, False, id="null-top-level-code"),
        pytest.param({"type": "unknown"}, False, id="unknown-type"),
        pytest.param(RATE_LIMIT, True, id="ordinary-rate-limit"),
        pytest.param(RATE_LIMIT | {"details": {"other": "field"}}, True, id="no-detail-code"),
        pytest.param(
            RATE_LIMIT | {"code": "rate_limit_exceeded"}, True, id="recognised-top-level-code"
        ),
    ],
)
def test_messages_429_body(error, retry):
    assert (
        messages_retryable_status(429, canonical_json({"type": "error", "error": error})) is retry
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("name", "kind"),
    [(name, kind) for name in [*NAMES, "openai-compatible"] for kind in ("completion", "stream")]
    + [("openai-compatible", "embedding")],
)
async def test_provider_retry_directive_at_wire(
    world, monkeypatch, request, name, kind, prepared_litellm
):
    dest, keys, writes = world.target(prefix="dst"), Keys(), Writes(monkeypatch)
    await world.install(permit("*"), destinations={dest.id: "public"})
    rate = RATE_LIMIT if name == "anthropic" else {"code": "rate_limit_exceeded"}
    # Each constructed error has a valid second reply ready, including the permanent refusals.
    cases = [
        ("rate-limit", 429, rate, (), True),
        (
            "repeated-member",
            429,
            b'{"note":"fixture","note":"fixture","error":' + canonical_json(rate) + b"}",
            (),
            False,
        ),
        ("explicit-veto", 500, {}, ("false",), False),
        ("absent", 500, {}, (), True),
        ("true", 500, {}, (" \tTrUe\t ",), True),
        ("mixed-case-veto", 500, {}, (" \tFaLsE\t ",), False),
        ("unknown", 500, {}, ("yes",), False),
        ("empty", 500, {}, ("",), False),
        ("repeated", 500, {}, ("false", "true"), False),
        ("permanent-with-true", 400, {}, ("true",), False),
        ("rate-limit-with-veto", 429, rate, ("false",), False),
    ]
    if name == "anthropic":
        cases.append(("spend-limit", 429, SPEND_LIMIT, (), False))

    outcomes = []
    async with peer() as (url, received, connections, replies):
        adapter = (
            embedder(world, dest, url, keys, classify=lambda _ctx, _text: "public")
            if kind == "embedding"
            else messages.provider(world, dest, url, keys, name, prepared_litellm)
        )
        dns = lookups(adapter, monkeypatch)
        backoff = Backoff()
        adapter.transport.retries = backoff.policy()
        for case, status, error, directives, retry in cases:
            body = (
                error
                if isinstance(error, bytes)
                else canonical_json({"type": "error", "error": error})
            )
            replies.extend(
                (
                    Exchange(
                        parts=(body,),
                        media="application/json",
                        status=status,
                        retry_directives=directives,
                    ),
                    exchange(kind, name),
                )
            )
            before, ctx = len(received), world.request()
            writes.changes.clear()
            delivered, failure = [], None
            try:
                await call(adapter, ctx, kind, delivered)
            except DeliveryFailed as exc:
                failure = exc.problem_details()["type"]
            observed = await adapter.readback(ctx, writes.changes[-1][0].id)
            attempts = [attempt.unpack() for attempt in observed.call.attempts]
            raw = {
                "case": case,
                "first_status": status,
                "error_body_utf8": body.decode("utf-8"),
                "retry_directives": directives,
                "requests": len(received) - before,
                "connections": len(connections) - before,
                "resolutions": len(dns) - before,
                "statuses": [attempt["status"] for attempt in attempts],
                "decisions": [attempt["decision"] for attempt in attempts],
                "observation_ids": sorted({row.id for row, _ in writes.changes}),
            }
            result = {
                "case": case,
                "error": failure,
                "state": observed.call.state,
                "output": delivered,
            }
            request.node.user_properties.extend(
                [("raw", json.dumps(raw)), ("delivered", json.dumps(result))]
            )
            outcomes.append((case, retry, status, raw, result))
            replies.clear()

    for case, retry, status, raw, result in outcomes:
        count = 2 if retry else 1
        assert raw["requests"] == raw["connections"] == raw["resolutions"] == count, case
        assert raw["statuses"] == ([status, 200] if retry else [status]), case
        assert len(set(raw["decisions"])) == count and len(raw["observation_ids"]) == 1, case
        assert result["state"] == ("completed" if retry else "failed"), case
        if retry:
            assert result["error"] is None
            if kind == "embedding":
                assert tuple(result["output"]) == VECTORS
            else:
                assert (
                    result["output"][-1][1]
                    and "".join(text for text, _ in result["output"]) == TEXT
                )
        else:
            assert result["error"] == "urn:eaief:problem:delivery-failed"
            assert result["output"] == []


@pytest.mark.anyio
async def test_duplicate_response_preserves_only_safe_failure_evidence(world, monkeypatch, caplog):
    dest, keys, writes = world.target(prefix="dst"), Keys(), Writes(monkeypatch)
    await world.install(permit("*"), destinations={dest.id: "public"})
    # Keep the constructed response fixed; only the classification of its test label changes.
    label = "Workshop-" + uuid4().hex
    wire_label = label.replace("-", r"\u002d")
    body = ('{"note":"' + wire_label + '","note":"Other label"}').encode("ascii")
    async with peer() as (url, received, _, replies):
        model = messages.provider(world, dest, url, keys, "openai-compatible")
        ctx = world.request()
        replies.append(Exchange(parts=(body,), media="application/json"))
        with pytest.raises(InvalidModelOutput) as invalid:
            await model.complete(ctx, model_request())
        stored = await model.readback(ctx, writes.changes[-1][0].id)
        assert stored.call.state == "failed"
        assert stored.output == invalid.value.raw_output == body.decode()
        assert wire_label not in str(invalid.value.problem_details())

        ctx = world.request()
        writes.changes.clear()
        caplog.clear()
        caplog.set_level(logging.DEBUG)
        keys.value = SecretStr(label)
        replies.append(Exchange(parts=(body,), media="application/json"))
        with pytest.raises(DeliveryFailed) as refused:
            await model.complete(ctx, model_request())
        stored = await model.readback(ctx, writes.changes[-1][0].id)
        assert stored.call.state == "failed" and stored.output is None
        assert getattr(refused.value, "raw_output", None) is None
        assert refused.value.__context__ is None
        assert wire_label not in str(refused.value.problem_details()) + caplog.text
        await assert_redacted(
            keys, world, ctx, [row for row, _ in writes.changes], caplog, refused.value
        )

        ctx = world.request()
        replies.append(exchange("completion", "openai-compatible"))
        final = await model.complete(ctx, model_request())
        assert final.text == TEXT and final.final
        assert len(received) == 3


def test_messages_options_roles_and_schemas(revisions):
    with pytest.raises(ConfigurationError):
        MessagesOptions("invalid", 1)
    with pytest.raises(ConfigurationError):
        MessagesOptions(messages.OPTIONS["protocol_version"], 0)
    offered = revisions("cap") | dict(
        name="read_count",
        input_schema={
            "type": "object",
            "properties": {"count": {"type": "integer"}},
            "required": ["count"],
        },
        output_schema={},
        effect="read",
        permissions=[],
        cost_unit="call",
        supports_idempotency=True,
    )
    req = model_request(
        messages=[
            {"role": "system", "content": "Answer with a count."},
            {"role": "user", "content": "How many?"},
        ],
        tools=[offered],
        output_schema={"type": "integer"},
    )
    wire = json.loads(messages_request(req, 40))
    assert wire["system"] == [{"type": "text", "text": "Answer with a count."}]
    assert wire["messages"] == [{"role": "user", "content": "How many?"}]
    assert wire["output_config"]["format"]["schema"] == {"type": "integer"}
    assert wire["tools"] == [{"name": offered["name"], "input_schema": offered["input_schema"]}]
    for roles in (["tool"], ["user", "system"], ["system"]):
        with pytest.raises(InvalidValue):
            messages_request(
                model_request(
                    messages=[{"role": role, "content": "English text."} for role in roles]
                ),
                40,
            )
    with pytest.raises(InvalidValue):
        messages_request(model_request(tools=[offered, offered]), 40)
    req = model_request(tools=[offered])
    original = messages.MESSAGE["response"]
    for value, valid in ((4, True), ("4", False), (4, True)):
        response = original | {
            "stop_reason": "tool_use",
            "content": [
                {
                    "type": "tool_use",
                    "name": "read_count",
                    "id": "proposal",
                    "input": {"count": value},
                }
            ],
        }
        raw = canonical_json(response).decode()
        if valid:
            reply = decode_message(req, "request", raw)
            assert reply.chunk.tool_calls[0].unpack()["arguments"] == {"count": 4}
        else:
            with pytest.raises(InvalidModelOutput):
                decode_message(req, "request", raw)
    for bad in (
        {"type": "error"},
        {"stop_reason": "refusal"},
        {"content": [{"type": "unknown"}]},
        {"usage": {"input_tokens": True}},
    ):
        with pytest.raises(InvalidModelOutput):
            decode_message(req, "request", canonical_json(original | bad).decode())
    missing = decode_message(req, "request", canonical_json(original | {"usage": {}}).decode())
    assert missing.prompt_tokens.count is None and missing.completion_tokens.basis == "unknown"


@pytest.mark.anyio
async def test_messages_cache_usage_and_authentication_fields(world, monkeypatch):
    dest, keys = world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    captured = []
    from contextlib import asynccontextmanager

    from eaief.adapters.http import HTTPPost

    original = HTTPPost.stream

    @asynccontextmanager
    async def checked(self, body, headers, **kwargs):
        captured.append(
            (
                headers.get("x-api-key") == keys.value.get_secret_value(),
                "authorization" in headers,
                headers.get("anthropic-version"),
            )
        )
        async with original(self, body, headers, **kwargs) as response:
            yield response

    monkeypatch.setattr(HTTPPost, "stream", checked)
    async with peer() as (url, _received, _connections, replies):
        model = messages.provider(world, dest, url, keys)
        for cache in (0, 6, 0):
            response = messages.MESSAGE["response"] | {
                "usage": {"input_tokens": 10, "output_tokens": 3, "cache_read_input_tokens": cache}
            }
            replies.append(Exchange(parts=(canonical_json(response),), media="application/json"))
            ctx = world.request()
            result = await model.complete(ctx, model_request())
            obs = await model.readback(ctx, result.observation.id)
            assert obs.call.prompt_tokens.count == 10 + cache
            assert (obs.call.cost.amount is None) == bool(cache)
        assert captured == [(True, False, messages.OPTIONS["protocol_version"])] * 3


@pytest.mark.anyio
async def test_messages_streamed_tools_and_malformed_events(world, revisions):
    from eaief.adapters.models._transport import StreamAttempt
    from eaief.adapters.models.anthropic import MessageStream

    dest = world.target(prefix="dst")
    await world.install(permit("*"), destinations={dest.id: "public"})
    shape = {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]}
    offered = revisions("cap") | dict(
        name="count_files",
        input_schema=shape,
        output_schema={},
        effect="read",
        permissions=[],
        cost_unit="call",
        supports_idempotency=True,
    )
    events = [
        json.loads(line[6:])
        for line in messages.STREAM["response"].splitlines()
        if line.startswith("data: ")
    ]

    def block(kind, **fields):
        return {"type": kind, "index": 0, **fields}

    stop = {
        "type": "message_delta",
        "delta": {"stop_reason": "tool_use"},
        "usage": {"output_tokens": 3},
    }
    tool_start = block(
        "content_block_start",
        content_block={"type": "tool_use", "id": "proposal", "name": "count_files", "input": {}},
    )
    async with peer() as (url, _raw, _connections, replies):
        provider = messages.provider(world, dest, url, Keys())
        for value, valid in (("4}", True), ('"4"}', False), ("4}", True)):
            frames = [
                events[0],
                {"type": "ping"},
                tool_start,
                *(
                    block(
                        "content_block_delta",
                        delta={"type": "input_json_delta", "partial_json": piece},
                    )
                    for piece in ('{"count":', value)
                ),
                block("content_block_stop"),
                stop,
                events[-1],
            ]
            body = b"".join(b"data: " + canonical_json(frame) + b"\n\n" for frame in frames)
            replies.append(Exchange(parts=(body,)))
            stream = await provider.complete(
                world.request(), model_request(stream=True, tools=[offered])
            )
            if valid:
                chunks = [chunk async for chunk in stream]
                assert (
                    len(chunks) == 1
                    and chunks[0].final
                    and chunks[0].tool_calls[0].unpack()["arguments"] == {"count": 4}
                )
            else:
                with pytest.raises(InvalidModelOutput):
                    await anext(stream)
    # Feed malformed envelopes into the same decoder independently of the journal.
    attempt = StreamAttempt(None, None, None)
    for frames in (
        [events[-1]],
        [events[0] | {"message": {}}],
        [events[0], events[2]],
        [events[0], events[1] | {"index": False}],
        [events[0], events[1] | {"content_block": {}}],
        [events[0], events[1], events[2] | {"delta": {"type": "unknown"}}],
        [events[0], events[1], events[4], events[5], events[2]],
        [*events, events[-1]],
        [events[0], events[5] | {"usage": 5}],
    ):
        decoder = MessageStream()
        with pytest.raises(InvalidModelOutput):
            for frame in frames:
                decoder.receive(canonical_json(frame).decode(), attempt)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("name", "kind"),
    [(name, kind) for name in [*NAMES, "openai-compatible"] for kind in ("completion", "stream")]
    + [("openai-compatible", "embedding")],
)
async def test_response_inspection_before_retention(
    world, name, kind, prepared_litellm, monkeypatch, caplog, request
):
    from tests.providers.inspection import (
        documents,
        framed,
        split_label,
        text_fragments,
        tool_reply,
    )

    dest, keys, writes = world.target(prefix="dst"), Keys(), Writes(monkeypatch)
    await world.install(permit("*"), destinations={dest.id: "public"})
    # The input is always a constructed label. The same containment policy also applies when
    # a broken document contains only public text.
    label = 'Exhibit"' + uuid4().hex
    literal = "Exhibit-" + uuid4().hex
    cases = {case: framed(raw, name, kind) for case, raw in documents(label, literal).items()}
    if kind == "stream":
        cases["split-literal"] = text_fragments(name, (literal[:5], literal[5:]))
        cases["split-quoted"] = text_fragments(name, split_label(label))
    if kind != "embedding":
        for field in ("name", "arguments"):
            cases["tool-" + field] = tool_reply(name, kind, field, label)
    cases["healthy"] = exchange(kind, name)
    replay_rows = []
    async with peer() as (url, received, connections, replies):
        adapter = (
            embedder(world, dest, url, keys, classify=lambda _ctx, _text: "public")
            if kind == "embedding"
            else messages.provider(world, dest, url, keys, name, prepared_litellm)
        )
        for case, response in cases.items():
            keys.value = SecretStr(literal if case in ("literal", "split-literal") else label)
            ctx = world.request()
            writes.changes.clear()
            caplog.clear()
            caplog.set_level(logging.DEBUG)
            before = len(received)
            replies.append(response)
            delivered = []
            error = None
            try:
                await call(adapter, ctx, kind, delivered)
            except (InvalidModelOutput, DeliveryFailed) as problem:
                error = problem
            row = await adapter.readback(ctx, writes.changes[-1][0].id)
            attempts = len(row.call.attempts)
            wire = {
                "case": case,
                "http": response.status,
                "bytes": sum(map(len, response.parts)),
                "requests": len(received) - before,
                "connections": len(connections) - before,
                "attempts": attempts,
            }
            diagnostic = getattr(error, "raw_output", None)
            result = {
                "case": case,
                "state": row.call.state,
                "observations": len({record.id for record, _ in writes.changes}),
                "problem": error.code if error else None,
                "diagnostic_present": diagnostic is not None,
                "stored_output_present": row.output is not None,
                "delivered_items": len(delivered),
            }
            request.node.user_properties.extend(
                [("raw", json.dumps(wire)), ("delivered", json.dumps(result))]
            )
            assert wire["requests"] == wire["connections"] == attempts == 1, case
            assert result["observations"] == 1, case
            if case == "healthy":
                assert row.call.state == "completed" and error is None
                if kind == "embedding":
                    assert tuple(delivered) == VECTORS
                else:
                    assert delivered[-1][1] and "".join(text for text, _ in delivered) == TEXT
            else:
                keep = case == "harmless-invalid" and kind != "embedding"
                assert isinstance(error, InvalidModelOutput if keep else DeliveryFailed), case
                assert row.call.state == "failed" and not delivered and not row.call.tool_calls, (
                    case
                )
                expected = '{"note":"Workshop sample"}' if keep else None
                assert diagnostic == row.output == expected, case
                assert error.__context__ is error.__cause__ is None, case
                quoted = json.dumps(keys.value.get_secret_value())[1:-1]
                await assert_redacted(
                    keys,
                    world,
                    ctx,
                    [r for r, _ in writes.changes],
                    caplog,
                    error,
                    spellings=(quoted,),
                )
            if kind == "completion" and case in ("truncated", "healthy"):
                async with transaction(world.database.store, ctx, False) as unit:
                    source = await (await unit.repository(ModelInputRecord)).get(row.input_record)
                replay_rows.append((model_request(), source, row))

        if name == "litellm":
            _, directories, _ = request.getfixturevalue("native_litellm_application")
            spellings = (literal.encode(), label.encode(), json.dumps(label)[1:-1].encode())
            for directory in directories:
                for path in directory.rglob("*"):
                    if path.is_file():
                        data = path.read_bytes()
                        if any(value in data for value in spellings):
                            raise AssertionError("The worker retained the test label.")
        if replay_rows:
            from tests.contract.test_scripted_provider import provider as player

            replay = player(world, dest, ScriptedExchanges.replay(2, replay_rows))
            before = len(received)
            writes.changes.clear()
            ctx = world.request()
            with pytest.raises(DeliveryFailed) as failed:
                await replay.complete(ctx, model_request())
            observed = await replay.readback(ctx, writes.changes[-1][0].id)
            assert observed.call.state == "failed" and observed.output is None
            assert getattr(failed.value, "raw_output", None) is None
            assert (await replay.complete(world.request(), model_request())).text == TEXT
            assert len(received) == before
            request.node.user_properties.extend(
                [
                    ("raw", json.dumps({"case": "scripted-replay", "requests": 0})),
                    (
                        "delivered",
                        json.dumps(
                            {
                                "case": "scripted-replay",
                                "first": "failed",
                                "output": None,
                                "next": TEXT,
                            }
                        ),
                    ),
                ]
            )


@pytest.mark.anyio
async def test_joined_messages_blocks_are_checked_before_delivery_or_diagnostic(
    world, monkeypatch, request
):
    dest, keys, writes = world.target(prefix="dst"), Keys(), Writes(monkeypatch)
    await world.install(permit("*"), destinations={dest.id: "public"})
    keys.value = SecretStr("Workshop-" + uuid4().hex)
    label = keys.value.get_secret_value()
    async with peer() as (url, received, _, replies):
        model = messages.provider(world, dest, url, keys)
        send, decode = model.transport.stream, model._reply
        closed, local_checks = set(), []

        @asynccontextmanager
        async def track_close(ctx, *args, **kwargs):
            try:
                async with send(ctx, *args, **kwargs) as attempt:
                    yield attempt
            finally:
                closed.add(ctx.request_id)

        async def verify_close(req, request_id, raw, budget):
            local_checks.append(request_id in closed)
            return await decode(req, request_id, raw, budget)

        monkeypatch.setattr(model.transport, "stream", track_close)
        monkeypatch.setattr(model, "_reply", verify_close)
        for schema in (None, {"type": "integer"}):
            ctx = world.request()
            blocks = [{"type": "text", "text": piece} for piece in (label[:8], label[8:])]
            body = canonical_json(messages.MESSAGE["response"] | {"content": blocks})
            replies.append(Exchange(parts=(body,), media="application/json"))
            with pytest.raises(DeliveryFailed) as caught:
                await model.complete(ctx, model_request(output_schema=schema))
            stored = await model.readback(ctx, writes.changes[-1][0].id)
            assert caught.value.__context__ is None and not hasattr(caught.value, "raw_output")
            assert stored.call.state == "failed" and stored.output is None
            case = "joined-schema-error" if schema else "joined-completion"
            request.node.user_properties.extend(
                [
                    (
                        "raw",
                        json.dumps(
                            {
                                "case": case,
                                "status": 200,
                                "blocks": len(blocks),
                                "bytes": len(body),
                                "requests": len(stored.call.attempts),
                            }
                        ),
                    ),
                    (
                        "delivered",
                        json.dumps(
                            {
                                "case": case,
                                "state": stored.call.state,
                                "diagnostic": None,
                                "output": stored.output,
                            }
                        ),
                    ),
                ]
            )
        replies.append(exchange("completion"))
        assert (await model.complete(world.request(), model_request())).text == TEXT
        assert local_checks == [True, True, True]
        assert len(received) == 3


@pytest.mark.anyio
async def test_uninspectable_public_sample_has_no_retained_failure_evidence(
    world, monkeypatch, request
):
    """Even a public label cannot be retained solely because the JSON inspection failed."""
    dest, keys, writes = world.target(prefix="dst"), Keys(), Writes(monkeypatch)
    await world.install(permit("*"), destinations={dest.id: "public"})
    raw = json.dumps({"note": 'Public "sample"'}).encode()
    async with peer() as (url, received, _, replies):
        adapter = messages.provider(world, dest, url, keys, "openai-compatible")
        for body, error, expected in [
            (raw, InvalidModelOutput, raw.decode()),
            (raw[:-1], DeliveryFailed, None),
        ]:
            replies.append(Exchange(parts=(body,), media="application/json"))
            ctx = world.request()
            before = len(received)
            with pytest.raises(error) as refused:
                await adapter.complete(ctx, model_request())
            observed = await adapter.readback(ctx, writes.changes[-1][0].id)
            assert observed.call.state == "failed" and observed.output == expected
            assert getattr(refused.value, "raw_output", None) == expected
            assert len(received) - before == 1
            request.node.user_properties.extend(
                [
                    ("raw", json.dumps({"bytes": len(body), "requests": 1})),
                    (
                        "delivered",
                        json.dumps({"problem": refused.value.code, "evidence": expected}),
                    ),
                ]
            )
        replies.append(exchange("completion", "openai-compatible"))
        assert (await adapter.complete(world.request(), model_request())).text == TEXT
