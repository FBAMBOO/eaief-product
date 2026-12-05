"""The local script uses canonical requests, durable reservations and ordinary authorized reads."""

import asyncio
import sys
from contextlib import contextmanager
from dataclasses import replace

import anyio
import pytest

from eaief.adapters.models._access import JournalAccess
from eaief.adapters.models.accounting import PriceTable
from eaief.adapters.models.scripted import ScriptedExchanges, ScriptedProvider, ScriptRevision
from eaief.adapters.models.validation import InvalidModelOutput
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import DeliveryFailed, InvalidValue, ObservationUnconfirmed, PolicyDenied
from eaief.model import ModelInputRecord
from eaief.ports import transaction
from eaief.ports.testing import models as model_kit
from tests.contract.test_model_observation_recovery import MODEL, Writes, request
from tests.policy.examples import permit

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A1", "WP08-A2", "WP08-A3", "WP08-A4", "WP08-A5"),
    pytest.mark.case("scripted-model"),
]


@contextmanager
def network_events(enabled):
    events = []
    active = enabled

    def observe(event, _args):
        if active and event in {"socket.connect", "socket.getaddrinfo"}:
            events.append(event)

    if enabled:
        sys.addaudithook(observe)
    try:
        yield events
    finally:
        active = False


def provider(world, destination, script, sleep=anyio.sleep):
    return ScriptedProvider(
        MODEL,
        JournalAccess(world.database.store, world.service, destination),
        world.database.clock,
        PriceTable([]),
        script,
        sleep=sleep,
    )


def revision(*entries):
    return ScriptedExchanges(
        ScriptRevision.model_validate_json(
            canonical_json(
                {
                    "revision": 7,
                    "exchanges": [
                        {"request": req.model_dump(mode="json"), "steps": steps}
                        for req, steps in entries
                    ],
                }
            )
        )
    )


@pytest.mark.anyio
async def test_scripted_fragments_labels_and_ordered_authorized_replay(world, monkeypatch):
    dest = world.target(prefix="dst")
    await world.install(permit("*"), destinations={dest.id: "public"})
    req = request()
    streaming = request(stream=True)
    sleeping = []

    async def delay(seconds):
        sleeping.append(seconds)

    script = revision(
        (
            req,
            [
                {"text": "Three ", "delay": 2},
                {
                    "text": "cards.",
                    "prompt_tokens": {
                        "basis": "estimated",
                        "count": 3,
                        "estimator": "fixture counter",
                    },
                    "completion_tokens": {"basis": "actual", "count": 2},
                },
            ],
        ),
        (streaming, [{"text": "First "}, {"text": "page."}]),
    )
    model = provider(world, dest, script, delay)
    assert (await model.capabilities(world.ctx)).name == "scripted"
    writes = Writes(monkeypatch)
    ctx = world.request()
    with network_events(world.database.name == "sqlite") as network:
        result = await model.complete(ctx, req)
        assert result.final and result.text == "Three cards." and result.trust == "untrusted"
        assert sleeping == [2] and result.observation.revision == 2
        seen = await model.readback(ctx, result.observation.id)
        assert (
            seen.call.prompt_tokens.estimator == "fixture counter"
            and seen.call.prompt_tokens.basis == "estimated"
        )
        assert seen.call.completion_tokens.basis == "actual" and seen.call.cost.basis == "unknown"
        assert seen.call.adapter_version.endswith("+script.7")
        assert len(writes.changes) == 2 and len(seen.call.attempts) == 1
        async with transaction(world.database.store, ctx, False) as unit:
            source = await (await unit.repository(ModelInputRecord)).get(seen.input_record)
        assert source.observed_input.encode() == canonical_json(req.model_dump(mode="json"))
        await model_kit.check_stream_confirmation(
            model,
            ctx,
            streaming,
            model.readback,
            expected_text="First page.",
            acknowledged=True,
            landed=True,
        )
        stream = await model.complete(ctx, streaming)
        parts = [chunk async for chunk in stream]
        assert [(p.text, p.final) for p in parts] == [
            ("First ", False),
            ("page.", False),
            ("", True),
        ]
        other = await model.readback(ctx, parts[-1].observation.id)
        assert (
            other.call.prompt_tokens.basis == "unknown" and other.call.prompt_tokens.count is None
        )
        with pytest.raises(InvalidValue):
            await model.complete(
                ctx, request(messages=[{"role": "user", "content": "A different request."}])
            )
        assert writes.changes[-1][0].call.state == "failed"
        with pytest.raises(InvalidValue):
            ScriptedExchanges.replay(8, [(streaming, source, seen)])
        replay = ScriptedExchanges.replay(8, [(req, source, seen), (req, source, seen)])
        player = provider(world, dest, replay)
        with pytest.raises(InvalidValue):
            replay.match(req)
        with pytest.raises(PolicyDenied):
            await replay.steps_for(req, replace(ctx, tenant="other-tenant"), player.transport)
        with pytest.raises(InvalidValue):
            await anext(await player.complete(ctx, streaming))
        await world.install(permit("egress.model"), destinations={dest.id: "public"})
        with pytest.raises(PolicyDenied):
            await player.complete(ctx, req)
        await world.install(permit("*"), destinations={dest.id: "public"})
        for _ in range(2):
            await model_kit.check_completion_confirmation(
                player,
                ctx,
                req,
                player.readback,
                expected_text="Three cards.",
                acknowledged=True,
                landed=True,
            )
        with pytest.raises(InvalidValue):
            await player.complete(ctx, req)
        assert not network


@pytest.mark.anyio
async def test_scripted_failure_withholds_final_and_cancel_closes_handle(world, monkeypatch):
    dest = world.target(prefix="dst")
    await world.install(permit("*"), destinations={dest.id: "public"})
    schema = {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]}
    structured = request(stream=True, output_schema=schema)
    request_ok = request()
    started = asyncio.Event()

    async def pause(_):
        started.set()
        await anyio.sleep_forever()

    writes = Writes(monkeypatch)
    for text, valid in [('{"count":"four"}', False), ('{"count":4}', True)]:
        model = provider(world, dest, revision((structured, [{"text": text}])))
        ctx = world.request()
        stream = await model.complete(ctx, structured)
        first = await anext(stream)
        assert first.text == text and not first.final
        if valid:
            assert (await anext(stream)).final
        else:
            with pytest.raises(InvalidModelOutput):
                await anext(stream)
        observed = await model.readback(ctx, first.observation.id)
        assert observed.output == text and observed.call.state == (
            "completed" if valid else "failed"
        )
    model = provider(world, dest, revision((request_ok, [{"text": "Withheld."}])))
    writes.fault = (2, "unknown")
    with pytest.raises(ObservationUnconfirmed) as failed:
        await model.complete(world.request(), request_ok)
    assert (await model.readback(world.ctx, failed.value.observation)).call.state == "incomplete"
    writes.fault = None
    model = provider(
        world, dest, revision((request_ok, [{"delay": 3, "text": "Withheld."}])), pause
    )
    ctx = world.request()
    task = asyncio.create_task(model.complete(ctx, request_ok))
    await started.wait()
    await model.cancel(ctx, ctx.request_id)
    with pytest.raises(DeliveryFailed):
        await task
    assert not model._active and writes.changes[-1][0].call.state == "cancelled"


@pytest.mark.anyio
async def test_scripted_tool_data_and_explicit_failure_steps(world, revisions, monkeypatch):
    schema = {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]}
    offered = revisions("cap") | dict(
        name="count_cards",
        input_schema=schema,
        output_schema={},
        effect="read",
        permissions=[],
        cost_unit="call",
        supports_idempotency=True,
    )
    req = request(tools=[offered])
    dest = world.target(prefix="dst")
    await world.install(permit("*"), destinations={dest.id: "public"})
    writes = Writes(monkeypatch)
    for args, valid in [({"count": "two"}, False), ({"count": 2}, True)]:
        step = {"tool_calls": [{"id": "card-count", "name": "count_cards", "arguments": args}]}
        model = provider(world, dest, revision((req, [step])))
        if valid:
            result = await model.complete(world.request(), req)
            assert result.tool_calls[0].unpack() == step["tool_calls"][0]
        else:
            with pytest.raises(InvalidModelOutput):
                await model.complete(world.request(), req)
        assert writes.changes[-1][0].call.state == ("completed" if valid else "failed")
    for reason in ("failed", "refusal", "cancelled", "timed_out"):
        model = provider(world, dest, revision((req, [{"error": reason}])))
        with pytest.raises(DeliveryFailed):
            await model.complete(world.request(), req)
        row = writes.changes[-1][0]
        assert (
            row.call.state == ("failed" if reason == "refusal" else reason) and row.output is None
        )
