"""Advance the provider clock at real I/O boundaries and account for every borrowed resource."""

import asyncio
import json
from contextlib import contextmanager

import anyio
import pytest
from anyio.abc import SocketAttribute

from eaief.adapters.http import HTTPBudget, Limits
from eaief.kernel.errors import DeliveryFailed
from tests.contract.test_embedding_observation_recovery import VECTORS, embedder
from tests.contract.test_model_observation_recovery import TEXT, Writes, provider
from tests.contract.test_model_streaming import FIRST
from tests.contract.test_provider_retries import call, success
from tests.policy.examples import permit
from tests.providers.clock import ManualTime
from tests.providers.credentials import assert_redacted
from tests.providers.peer import single_connection
from tests.security.test_provider_transport import Keys

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A4", "WP08-A5", "WP08-A6"),
    pytest.mark.case("provider-io-deadlines"),
]


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["completion", "stream", "embedding"])
async def test_injected_timeouts_release_resources_and_withhold_success(
    world, monkeypatch, caplog, operation, request
):
    dest, keys = world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    writes = Writes(monkeypatch)
    for target in ("connect", "first_byte", "between_fragments", "total", None):
        raw, delivered = await exercise_deadline(
            world, monkeypatch, caplog, operation, target, dest, keys, writes
        )
        request.node.user_properties.extend(
            [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
        )


async def exercise_deadline(
    world,
    monkeypatch,
    caplog,
    operation,
    target,
    dest,
    keys,
    writes,
    *,
    make_model=provider,
    exchange=None,
    first=FIRST,
):
    config = Limits(connect=2, first_byte=3, read=12 if target == "total" else 4, total=10)
    original_limit = HTTPBudget.limit
    original_connect = anyio.connect_tcp
    timer = ManualTime()
    entered = asyncio.Event()
    closed = asyncio.Event()
    accepted = []
    raw = []
    outgoing = exchange or success(operation)
    raw_body = b"".join(outgoing.parts)
    prefix = first if operation == "stream" else raw_body[:2]
    native = []
    ctx = world.request()
    problem = None
    start = len(writes.changes)
    connections_before = set(asyncio.all_tasks())

    @contextmanager
    def observed(budget, phase="total", seconds=None):
        with original_limit(budget, phase, seconds):
            if phase == ("between_fragments" if target == "total" else target):
                entered.set()
            yield

    async def connect(*args, **kwargs):
        stream = await original_connect(*args, **kwargs)
        native.append(stream.extra(SocketAttribute.raw_socket))
        if target == "connect":
            timer.now += 2.5
        return stream

    async def serve(reader, writer):
        accepted.append(True)
        if target == "connect":
            assert await reader.read() == b""
            closed.set()
            return
        headers = await reader.readuntil(b"\r\n\r\n")
        length = next(
            int(line.split(b":", 1)[1])
            for line in headers.splitlines()
            if line.lower().startswith(b"content-length:")
        )
        raw.append(await reader.readexactly(length))
        if target == "first_byte":
            await entered.wait()
            timer.now += 3.5
        response = f"HTTP/1.1 200 OK\r\nContent-Type: {outgoing.media}\r\nContent-Length: {len(raw_body)}\r\n\r\n".encode()
        writer.write(response + prefix)
        await writer.drain()
        if target in ("between_fragments", "total"):
            await entered.wait()
            timer.now += 4.5 if target == "between_fragments" else 10.5
        writer.write(raw_body[len(prefix) :])
        await writer.drain()
        assert await reader.read() == b""
        closed.set()

    with monkeypatch.context() as patch:
        patch.setattr(HTTPBudget, "limit", observed)
        patch.setattr(anyio, "connect_tcp", connect)
        async with single_connection(serve) as port:
            url = f"http://127.0.0.1:{port}/configured"
            adapter = (
                embedder(world, dest, url, keys, classify=lambda _ctx, _text: "public")
                if operation == "embedding"
                else make_model(world, dest, url, keys)
            )
            adapter.transport.clock = timer.clock
            client = adapter.transport._http
            client.limits = client.client.limits = config
            delivered = []
            if target:
                with pytest.raises(DeliveryFailed) as refused:
                    await call(adapter, ctx, operation, delivered)
                problem = refused.value
                assert keys.value.get_secret_value() not in str(refused.value.problem_details())
                assert refused.value.__context__ is refused.value.__cause__ is None
            else:
                await call(adapter, ctx, operation, delivered)
    assert set(asyncio.all_tasks()) == connections_before and closed.is_set()
    assert len(accepted) == len(native) == 1 and all(sock.fileno() == -1 for sock in native)
    assert len(raw) == int(target != "connect")
    rows = [row for row, _ in writes.changes[start:]]
    assert [row.call.state for row in rows] == [
        "incomplete",
        "timed_out" if target else "completed",
    ]
    assert rows[0].id == rows[1].id and len(rows[-1].call.attempts) == 1
    observed_row = await adapter.readback(ctx, rows[0].id)
    if target:
        # The total or inter-fragment limit can expire after provisional streaming data.
        assert delivered == (
            [("Four ", False)]
            if operation == "stream" and target in ("between_fragments", "total")
            else []
        )
        assert observed_row.call.finish_reason == target
        assert observed_row.call.prompt_tokens.basis == observed_row.call.cost.basis == "unknown"
        assert observed_row.call.cost.amount is None
    else:
        expected = {
            "completion": [(TEXT, True)],
            "stream": [("Four ", False), ("cases.", False), ("", True)],
            "embedding": list(VECTORS),
        }
        assert delivered == expected[operation]
    await assert_redacted(keys, world, ctx, rows, caplog, problem)
    return (
        {
            "limit": target,
            "connections": len(native),
            "requests": len(raw),
            "peer_eof": closed.is_set(),
            "remaining_sockets": sum(sock.fileno() != -1 for sock in native),
            "remaining_tasks": len(set(asyncio.all_tasks()) - connections_before),
        },
        {
            "limit": target,
            "state": observed_row.call.state,
            "reason": observed_row.call.finish_reason,
            "chunks_or_vectors": delivered,
            "usage_basis": observed_row.call.prompt_tokens.basis,
            "cost_basis": observed_row.call.cost.basis,
        },
    )


@pytest.mark.anyio
async def test_silent_stream_expires_on_the_injected_clock(world, monkeypatch):
    from tests.contract.test_model_observation_recovery import request

    dest = world.target(prefix="dst")
    await world.install(permit("*"), destinations={dest.id: "public"})
    ctx = world.request()
    loop = asyncio.get_running_loop()
    timer = ManualTime()
    closed = asyncio.Event()
    pending = []

    async def serve(reader, writer):
        header = await reader.readuntil(b"\r\n\r\n")
        size = next(
            int(line.split(b":", 1)[1])
            for line in header.splitlines()
            if line.lower().startswith(b"content-length:")
        )
        pending.append(await reader.readexactly(size))
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n"
            + f"{len(FIRST):x}\r\n".encode()
            + FIRST
            + b"\r\n"
        )
        await writer.drain()
        assert await reader.read() == b""
        closed.set()

    def advance():
        timer.advance(3)

    limit = HTTPBudget.limit

    @contextmanager
    def observe(budget, phase="total", seconds=None):
        with limit(budget, phase, seconds):
            if phase == "between_fragments":
                loop.call_soon(advance)
            yield

    before = set(asyncio.all_tasks())
    async with single_connection(serve) as port:
        model = provider(world, dest, f"http://127.0.0.1:{port}/stream", Keys())
        client = model.transport._http
        client.limits = client.client.limits = Limits(connect=3, first_byte=3, read=2, total=10)
        with monkeypatch.context() as patch:
            model.transport.clock = timer.clock
            stream = await model.complete(ctx, request(stream=True))
            first = await anext(stream)
            assert first.text == "Four " and not first.final
            patch.setattr(HTTPBudget, "limit", observe)
            with pytest.raises(DeliveryFailed):
                await anext(stream)
    assert len(pending) == 1 and closed.is_set() and set(asyncio.all_tasks()) == before
    row = await model.readback(ctx, first.observation.id)
    assert row.call.state == "timed_out" and row.call.finish_reason == "between_fragments"
    assert row.output == "Four " and row.call.output_complete is False
    assert not timer.timers
