"""Exercise the constructed OpenAI-compatible stream at a native HTTP and storage boundary."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal

import anyio
import pytest

from eaief.adapters.models.validation import InvalidModelOutput
from eaief.kernel.errors import (
    DeliveryFailed,
    InvalidValue,
    MissingRecord,
    ObservationUnconfirmed,
    PolicyDenied,
)
from eaief.model import ModelInputRecord, ModelObservation
from eaief.ports import transaction
from tests.contract.test_model_observation_recovery import FILES, TEXT, Writes, provider, request
from tests.policy.examples import permit
from tests.providers.peer import single_connection
from tests.security.test_provider_transport import Keys

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A1", "WP08-A2", "WP08-A3", "WP08-A4", "WP08-A5", "WP08-A6"),
    pytest.mark.case("stream-final-confirmation"),
]

FIXTURE = json.loads((FILES / "exchanges/openai-stream.json").read_bytes())
EVENTS = FIXTURE["response"].encode().splitlines(keepends=True)
FIRST = b"".join(EVENTS[:2])
REST = b"".join(EVENTS[2:])
DONE = b"data: [DONE]\n\n"


@dataclass
class Exchange:
    parts: tuple[bytes, ...] = (FIRST, REST)
    pause: asyncio.Event | None = None
    watch_close: bool = False
    status: int = 200
    media: str = "text/event-stream; charset=utf-8"
    retry_after: str | None = None
    retry_directives: tuple[str, ...] = ()
    first_sent: asyncio.Event = field(default_factory=asyncio.Event)
    eof: asyncio.Event = field(default_factory=asyncio.Event)
    finished: asyncio.Event = field(default_factory=asyncio.Event)


@asynccontextmanager
async def peer(*, single=False):
    received, connections, replies = [], [], []

    async def serve(reader, writer):
        connections.append(True)
        reply = None
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            length = next(
                int(line.split(b":", 1)[1])
                for line in headers.splitlines()
                if line.lower().startswith(b"content-length:")
            )
            received.append(await reader.readexactly(length))
            if not replies:
                return
            reply = replies.pop(0)
            retry = f"Retry-After: {reply.retry_after}\r\n" if reply.retry_after else ""
            directives = "".join(f"X-Should-Retry: {value}\r\n" for value in reply.retry_directives)
            writer.write(
                (
                    f"HTTP/1.1 {reply.status} Test\r\nContent-Type: {reply.media}\r\n"
                    f"{retry}{directives}Transfer-Encoding: chunked\r\n\r\n"
                ).encode()
            )
            for idx, part in enumerate(reply.parts):
                if idx == 1 and reply.pause is not None:
                    await reply.pause.wait()
                writer.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                await writer.drain()
                reply.first_sent.set()
            if reply.watch_close:
                assert await reader.read() == b""
                reply.eof.set()
            else:
                writer.write(b"0\r\n\r\n")
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            if reply is not None:
                reply.finished.set()

    if single:
        async with single_connection(serve) as port:
            yield f"http://127.0.0.1:{port}/configured", received, connections, replies
        return
    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}/configured", received, connections, replies


def lookups(model, patch):
    events = []
    resolver = model.transport._http.client.resolve

    async def traced(host, port):
        events.append((host, port))
        return await resolver(host, port)

    patch.setattr(model.transport._http.client, "resolve", traced)
    return events


def event(delta, finish=None):
    value = dict(
        object="chat.completion.chunk", choices=[dict(index=0, delta=delta, finish_reason=finish)]
    )
    return b"data: " + json.dumps(value).encode() + b"\n\n"


@pytest.mark.anyio
async def test_final_chunk_requires_confirmed_storage(world, monkeypatch):
    dest, keys = world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    writes = Writes(monkeypatch)
    identities = set()
    async with peer() as (url, received, connections, replies):
        model = provider(world, dest, url, keys)
        dns = lookups(model, monkeypatch)
        for fault in (
            None,
            (2, "rollback"),
            (2, "unknown"),
            (2, "landed"),
            (1, "rollback"),
            (1, "unknown"),
            (1, "landed"),
            None,
        ):
            writes.fault = fault
            ctx = world.request()
            before = len(received)
            sends = fault is None or fault[0] == 2
            if sends:
                replies.append(Exchange())
            stream = await model.complete(ctx, request(stream=True))
            delivered = []
            if fault is None:
                async for chunk in stream:
                    delivered.append(chunk)
                assert delivered[-1].final and delivered[-1].validation == "validated"
                assert delivered[-1].observation.revision == 2
                identifier = delivered[-1].observation.id
            else:
                with pytest.raises(ObservationUnconfirmed) as problem:
                    async for chunk in stream:
                        delivered.append(chunk)
                assert not problem.value.retryable and problem.value.__context__ is None
                assert not any(chunk.final for chunk in delivered)
                identifier = problem.value.problem_details()["observation"]
            assert identifier not in identities
            identities.add(identifier)
            assert [v.sequence for v in delivered] == list(range(len(delivered)))
            assert all(v.trust == "untrusted" and v.observation.id == identifier for v in delivered)
            assert [v.text for v in delivered if not v.final] == (
                ["Four ", "cases."] if sends else []
            )
            assert all(
                v.validation == "unvalidated" and v.observation.revision == 1
                for v in delivered
                if not v.final
            )
            assert (
                len(received)
                == len(connections)
                == len(keys.names)
                == len(dns)
                == before + int(sends)
            )
            assert not replies and not model._active
            if sends:
                assert json.loads(received[-1]) == FIXTURE["request"]
            if fault in ((1, "rollback"), (1, "unknown")):
                with pytest.raises(MissingRecord):
                    await model.readback(ctx, identifier)
                continue
            observed = await model.readback(ctx, identifier)
            assert observed.egress_decision is not None
            async with transaction(world.database.store, ctx, False) as unit:
                history = await (await unit.repository(ModelObservation)).history(identifier)
                recorded = await (await unit.repository(ModelInputRecord)).get(
                    observed.input_record
                )
            assert json.loads(recorded.observed_input) == FIXTURE["request"]
            assert history[0].call.state == "incomplete" and history[0].output is None
            if fault is None or fault == (2, "landed"):
                assert [v.revision for v in history] == [
                    1,
                    2,
                ] and observed.call.state == "completed"
                assert observed.output == TEXT and observed.call.output_complete is True
                assert [
                    u.count for u in (observed.call.prompt_tokens, observed.call.completion_tokens)
                ] == [10, 3]
                assert observed.call.cost.amount == Decimal("0.00600000000000000130")
            else:
                assert len(history) == 1 and observed.output is None
                assert observed.call.cost.amount is None and observed.call.cost.basis == "unknown"
                assert all(
                    u.basis == "unknown" and u.count is None
                    for u in (observed.call.prompt_tokens, observed.call.completion_tokens)
                )
            assert len(connections) == len(dns) == before + int(sends)
        assert len(identities) == 8
        assert all(
            set(group) == {"PolicyDecision", "ModelInputRecord", "ModelObservation"}
            for row, group in writes.changes
            if row.revision == 1
        )


@pytest.mark.anyio
async def test_incremental_delivery_and_egress_refusal(world, monkeypatch):
    dest, keys = world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    async with peer() as (url, received, connections, replies):
        model = provider(world, dest, url, keys)
        dns = lookups(model, monkeypatch)
        for classification in ("private", None):
            stream = await model.complete(
                world.request(), request(stream=True, classification=classification)
            )
            with pytest.raises(PolicyDenied):
                await anext(stream)
            assert not connections and not dns and not keys.names
        reply = Exchange(pause=asyncio.Event())
        replies.append(reply)
        ctx = world.request()
        stream = await model.complete(ctx, request(stream=True))
        with anyio.fail_after(5):
            first = await anext(stream)
            assert reply.first_sent.is_set() and first.text == "Four " and not first.final
            assert (await model.readback(ctx, first.observation.id)).call.state == "incomplete"
            reply.pause.set()
            rest = [chunk async for chunk in stream]
            await reply.finished.wait()
        assert [chunk.text for chunk in rest] == ["cases.", ""] and rest[-1].final
        assert len(dns) == len(connections) == len(received) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("how", ["paused", "explicit", "caller"])
async def test_stream_cancellation_accounts_for_the_connection_and_tasks(world, how):
    await cancel_stream(world, how)


async def cancel_stream(
    world, how, *, make_model=provider, first_fragment=FIRST, media="text/event-stream", caplog=None
):
    dest, ctx, keys = world.target(prefix="dst"), world.request(), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    before = set(asyncio.all_tasks())
    async with peer(single=True) as (url, received, connections, replies):
        model = make_model(world, dest, url, keys)
        reply = Exchange(parts=(first_fragment,), media=media, watch_close=True)
        replies.append(reply)
        stream = await model.complete(ctx, request(stream=True))
        first = await anext(stream)
        assert first.text == "Four " and not first.final
        with anyio.fail_after(5):
            if how == "paused":
                await model.cancel(ctx, ctx.request_id)
            else:
                entered = asyncio.Event()

                async def consume():
                    entered.set()
                    return await anext(stream)

                pending = asyncio.create_task(consume())
                await entered.wait()
                if how == "caller":
                    pending.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await pending
                else:
                    await model.cancel(ctx, ctx.request_id)
                    with pytest.raises(DeliveryFailed):
                        await pending
            await reply.eof.wait()
            await reply.finished.wait()
    assert asyncio.all_tasks() == before and not model._active
    assert len(received) == len(connections) == 1
    assert await anext(stream, None) is None
    with pytest.raises(InvalidValue):
        await model.cancel(ctx, ctx.request_id)
    observed = await model.readback(ctx, first.observation.id)
    assert observed.call.state == "cancelled" and observed.output == "Four "
    assert observed.call.output_complete is False and observed.call.cost.amount is None

    if caplog is not None:
        from tests.providers.credentials import assert_redacted

        await assert_redacted(keys, world, ctx, [observed], caplog)


@pytest.mark.anyio
async def test_truncated_and_invalid_streams_withhold_the_final_result(world, caplog):
    dest, keys = world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    canary = keys.value.get_secret_value()
    async with peer() as (url, received, connections, replies):
        model = provider(world, dest, url, keys)
        known = set()
        for reply, schema, raw, expected, failure in [
            (Exchange(), None, TEXT, TEXT, None),
            (Exchange(parts=(FIRST,)), None, "Four ", "Four ", DeliveryFailed),
            (
                Exchange(
                    parts=(FIRST, event({"content": canary[:6]}), event({"content": canary[6:]}))
                ),
                None,
                "Four ",
                "Four ",
                DeliveryFailed,
            ),
            (
                Exchange(parts=(event({"content": '"four"'}, "stop"), DONE)),
                {"type": "integer"},
                '"four"',
                '"four"',
                InvalidModelOutput,
            ),
            (
                Exchange(parts=(event({"content": "4"}, "stop"), DONE)),
                {"type": "integer"},
                "4",
                "4",
                None,
            ),
            (Exchange(status=401), None, None, "", DeliveryFailed),
            (Exchange(media="application/json"), None, None, "", DeliveryFailed),
            (Exchange(), None, TEXT, TEXT, None),
        ]:
            ctx = world.request()
            replies.append(reply)
            stream = await model.complete(ctx, request(stream=True, output_schema=schema))
            delivered = []
            if failure:
                with pytest.raises(failure) as problem:
                    async for chunk in stream:
                        delivered.append(chunk)
                assert not any(chunk.final for chunk in delivered)
                assert (
                    canary not in str(problem.value.problem_details())
                    and problem.value.__context__ is None
                )
            else:
                delivered = [chunk async for chunk in stream]
                assert delivered[-1].final
            assert "".join(chunk.text for chunk in delivered) == expected
            async with transaction(world.database.store, ctx, False) as unit:
                rows = await (await unit.repository(ModelObservation)).list()
            (row,) = [item for item in rows if item.id not in known]
            known.add(row.id)
            assert row.output == raw and row.call.output_complete is (failure is None)
            assert row.call.state == ("failed" if failure else "completed")
            assert canary not in row.model_dump_json() + caplog.text
        assert len(received) == len(connections) == 8


@pytest.mark.anyio
async def test_public_stream_confirmation_kit(world, monkeypatch):
    from eaief.ports.testing.models import check_stream_confirmation

    dest = world.target(prefix="dst")
    await world.install(permit("*"), destinations={dest.id: "public"})
    writes = Writes(monkeypatch)
    async with peer() as (url, received, connections, replies):
        model = provider(world, dest, url, Keys())
        for fault in [None, (2, "rollback"), (2, "unknown"), (2, "landed"), None]:
            writes.fault = fault
            replies.append(Exchange())
            await check_stream_confirmation(
                model,
                world.request(),
                request(stream=True),
                model.readback,
                expected_text=TEXT,
                acknowledged=fault is None,
                landed=fault in (None, (2, "landed")),
            )
        assert len(received) == len(connections) == 5


@pytest.mark.anyio
async def test_tool_fragments_are_validated_as_data_only_on_the_final_chunk(world, revisions):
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
    async with peer() as (url, received, connections, replies):
        model = provider(world, dest, url, Keys())
        for name, suffix, good in [
            ("count_files", "4}", True),
            ("count_files", '"4"}', False),
            ("not_offered", "4}", False),
            ("count_files", "4}", True),
        ]:
            head = dict(
                index=0,
                id="proposal",
                type="function",
                function={"name": name, "arguments": '{"count":'},
            )
            tail = dict(index=0, function={"arguments": suffix})
            replies.append(
                Exchange(
                    parts=(
                        event({"tool_calls": [head]}),
                        event({"tool_calls": [tail]}, "tool_calls"),
                        DONE,
                    )
                )
            )
            stream = await model.complete(world.request(), request(stream=True, tools=[offered]))
            if good:
                chunks = [v async for v in stream]
                assert len(chunks) == 1 and chunks[0].final
                assert chunks[0].tool_calls[0].unpack() == {
                    "id": "proposal",
                    "name": name,
                    "arguments": {"count": 4},
                }
            else:
                with pytest.raises(InvalidModelOutput) as invalid:
                    await anext(stream)
                assert invalid.value.raw_output == '{"count":' + suffix
        assert len(received) == len(connections) == 4
