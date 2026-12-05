"""Discover the installed factories and run portable rows at their normal adapter surfaces."""

import asyncio
import json
import os
from contextlib import asynccontextmanager

import pytest
from jsonschema import Draft202012Validator

from eaief.adapters.models._access import JournalAccess
from eaief.adapters.models.accounting import PriceTable
from eaief.adapters.providers import ProviderBinding
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.plugins import discover_plugins
from eaief.model import ObservationCost, TokenUsage
from eaief.ports.testing import embedder_kit, model_provider_kit
from tests.contract.test_embedding_observation_recovery import FIXTURE as VECTORS_FIXTURE
from tests.contract.test_embedding_observation_recovery import TEXTS, response
from tests.contract.test_model_observation_recovery import EXCHANGE, MODEL, TEXT, Writes
from tests.contract.test_model_observation_recovery import request as model_request
from tests.contract.test_model_streaming import lookups
from tests.policy.examples import permit
from tests.providers import ollama
from tests.providers.messages import MESSAGE, OPTIONS
from tests.providers.peer import single_connection
from tests.security.test_provider_transport import Keys, endpoint, peer

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A1", "WP08-A2", "WP08-A3", "WP08-A4", "WP08-A5"),
    pytest.mark.case("installed-model-provider"),
]


MODEL_NAMES = ["scripted", "openai-compatible", "anthropic"]
if os.environ.get("EAIEF_TEST_REQUIRE_LITELLM") == "1":
    MODEL_NAMES.append("litellm")


def options(name, entries):
    value = {"model": MODEL}
    if name == "anthropic":
        value.update(OPTIONS)
    if name == "scripted":
        value["script"] = {
            "revision": 4,
            "exchanges": [
                {"request": req.model_dump(mode="json"), "steps": steps} for req, steps in entries
            ],
        }
    return value


@pytest.mark.anyio
@pytest.mark.parametrize("name", MODEL_NAMES)
async def test_installed_model_egress_validation_and_capabilities(
    world, monkeypatch, name, request, prepared_litellm
):
    plugin = discover_plugins("eaief.models")[name]
    assert plugin.manifest.port == "ModelProvider"
    dest = world.target(prefix="dst")
    writes = Writes(monkeypatch)
    good = model_request()
    schema = model_request(output_schema={"type": "integer"})
    scripted_usage = {"basis": "estimated", "count": 10, "estimator": "script example"}
    config = options(
        name,
        [(good, [{"text": TEXT, "prompt_tokens": scripted_usage}]), (schema, [{"text": TEXT}])],
    )
    Draft202012Validator(plugin.manifest.configuration_schema).validate(config)
    with pytest.raises(ConfigurationError):
        plugin.factory(config | {"credential": "outside the public options"})
    remote = name != "scripted"
    exchange = {"anthropic": MESSAGE, "litellm": ollama.CHAT}.get(name, EXCHANGE)
    async with peer() as (url, raw, replies, connections):
        http = endpoint(world, dest, url, Keys())
        binding = ProviderBinding(
            http if remote else JournalAccess(world.database.store, world.service, dest),
            world.database.clock,
            PriceTable([]),
            litellm_converter=prepared_litellm,
        )
        adapter = plugin.factory(config)(binding)
        model_provider_kit.check_surface(adapter)

        async def seen():
            return writes.changes[-1][0]

        dns = lookups(adapter, monkeypatch) if remote else []

        def network():
            return (len(dns), len(connections))

        for allowed in (False, True):
            await world.install(
                permit("*" if allowed else "observation.read"), destinations={dest.id: "public"}
            )
            if remote and allowed:
                replies.append((200, canonical_json(exchange["response"])))
            ctx = world.request()
            await model_provider_kit.check_egress(
                adapter,
                ctx,
                good,
                network,
                permitted=allowed,
                networked=remote,
                expected_text=TEXT,
            )
        stored = await adapter.readback(ctx, (await seen()).id)
        actual = TokenUsage(basis="actual", count=10)
        estimate = TokenUsage(basis="estimated", count=10, estimator="script example")
        expected = {
            "prompt": actual if remote else estimate,
            "completion": TokenUsage(basis="actual", count=3)
            if remote
            else TokenUsage(basis="unknown", count=None),
            "cost": ObservationCost(basis="unknown", amount=None, currency=None, effective=None),
        }
        wrong_basis = estimate if remote else actual
        with pytest.raises(InvalidValue, match="accounting"):
            model_provider_kit.check_accounting(stored, **(expected | {"prompt": wrong_basis}))
        model_provider_kit.check_accounting(stored, **expected)
        if name == "litellm":
            raw_usage = {
                key: exchange["response"][key] for key in ("prompt_eval_count", "eval_count")
            }
            assert json.loads(raw[0][0]) == ollama.CHAT["request"]
        else:
            raw_usage = (
                exchange["response"]["usage"] if remote else {"prompt_tokens": scripted_usage}
            )
        request.node.user_properties.extend(
            [
                ("raw", json.dumps({"backend": name, "usage": raw_usage})),
                (
                    "delivered",
                    json.dumps(
                        {
                            "prompt": stored.call.prompt_tokens.model_dump(mode="json"),
                            "completion": stored.call.completion_tokens.model_dump(mode="json"),
                            "cost": stored.call.cost.model_dump(mode="json"),
                            "changed_basis_rejected": True,
                        }
                    ),
                ),
            ]
        )
        if remote:
            replies.append((200, canonical_json(exchange["response"])))
        await model_provider_kit.check_invalid_output(
            adapter, world.request(), schema, seen, expected_raw=TEXT
        )
        disabled = plugin.factory(
            config | {"features": {"streaming": False, "structured_output": False, "tools": False}}
        )(binding)
        manifest = await disabled.capabilities(world.ctx)
        assert "streaming" not in manifest.capabilities and "tools" not in manifest.capabilities
        count = len(writes.changes)
        for candidate in [model_request(stream=True), schema]:
            with pytest.raises(InvalidValue):
                await disabled.complete(world.request(), candidate)
        assert len(writes.changes) == count and len(raw) == (2 if remote else 0)


@pytest.mark.anyio
@pytest.mark.parametrize("name", MODEL_NAMES)
async def test_installed_model_cancellation_kit(world, monkeypatch, name, caplog, prepared_litellm):
    from tests.providers.credentials import assert_redacted

    keys = Keys()
    dest = world.target(prefix="dst")
    await world.install(permit("*"), destinations={dest.id: "public"})
    writes = Writes(monkeypatch)
    entered, closed = asyncio.Event(), asyncio.Event()
    requests = []

    async def serve(reader, writer):
        header = await reader.readuntil(b"\r\n\r\n")
        length = next(
            int(v.split(b":", 1)[1])
            for v in header.splitlines()
            if v.lower().startswith(b"content-length:")
        )
        requests.append(await reader.readexactly(length))
        entered.set()
        assert await reader.read() == b""
        closed.set()

    async def pause(_):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def exercise(access):
        adapter = discover_plugins("eaief.models")[name].factory(
            options(name, [(model_request(), [{"delay": 1, "text": TEXT}])])
        )(
            ProviderBinding(
                access,
                world.database.clock,
                PriceTable([]),
                sleep=pause,
                litellm_converter=prepared_litellm,
            )
        )

        async def observed():
            await closed.wait()
            return writes.changes[-1][0]

        def resources():
            active = len(adapter._active)
            peer_open = int(entered.is_set() and not closed.is_set() and name != "scripted")
            return (active, peer_open, peer_open)

        @asynccontextmanager
        async def running(consume):
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(consume())
                yield

        await model_provider_kit.check_cancellation(
            adapter,
            world.request(),
            model_request(),
            entered.wait,
            resources,
            observed,
            running=running,
        )

    before = set(asyncio.all_tasks())
    if name == "scripted":
        await exercise(JournalAccess(world.database.store, world.service, dest))
    else:
        async with single_connection(serve) as port:
            await exercise(endpoint(world, dest, f"http://127.0.0.1:{port}/model", keys))
    assert set(asyncio.all_tasks()) == before and len(requests) == int(name != "scripted")
    await assert_redacted(keys, world, world.ctx, [row for row, _ in writes.changes], caplog)


@pytest.mark.anyio
async def test_installed_embedding_runs_the_ordinary_port(world):
    dest = world.target(prefix="dst")
    await world.install(permit("*"), destinations={dest.id: "public"})
    reg = discover_plugins("eaief.embedders")["openai-compatible"]
    config = {"model": VECTORS_FIXTURE["request"]["model"], "dimension": 2}
    Draft202012Validator(reg.manifest.configuration_schema).validate(config)
    make = reg.factory(config)
    with pytest.raises(ConfigurationError):
        make(
            ProviderBinding(
                JournalAccess(world.database.store, world.service, dest),
                world.database.clock,
                PriceTable([]),
            )
        )
    async with peer() as (url, raw, replies, connections):
        adapter = make(
            ProviderBinding(
                endpoint(world, dest, url, Keys()),
                world.database.clock,
                PriceTable([]),
                query_classification=lambda _ctx, _text: "public",
            )
        )
        replies.extend([(200, response(0, 1)), (200, response(0)), (200, response(1))])
        await embedder_kit.check_behaviour(adapter, world.request(), TEXTS)
        assert len(raw) == len(connections) == 3 and not replies
