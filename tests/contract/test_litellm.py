"""Exercise core metadata discovery and cold optional conversion in their respective installs."""

import json
import os
import signal
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

from eaief.adapters.models.litellm import converter_environment
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import discover_plugins
from tests.contract.test_model_observation_recovery import EXCHANGE
from tests.contract.test_model_observation_recovery import request as model_request
from tests.providers import messages, ollama
from tests.security.test_provider_transport import Keys

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A1", "WP08-A2", "WP08-A6"),
    pytest.mark.case("optional-provider-boundary"),
]


@pytest.mark.anyio
async def test_litellm_core_discovery_and_missing_feature(world, monkeypatch):
    # Discovery reads installed metadata without touching or importing the optional distribution.
    if os.environ.get("EAIEF_TEST_REQUIRE_CORE_ONLY") == "1":
        assert find_spec("litellm") is None
    assert "litellm" not in sys.modules
    assert "litellm" in discover_plugins("eaief.models")
    monkeypatch.setattr("eaief.adapters.models.litellm.find_spec", lambda name: None)
    dest = world.target(prefix="dst")
    model = messages.provider(world, dest, "http://127.0.0.1:1/fixture", Keys(), "litellm")
    manifest = await model.capabilities(world.ctx)
    assert manifest.capabilities == () and manifest.limitations
    with pytest.raises(ConfigurationError, match="extra"):
        await model.complete(world.ctx, model_request())
    assert "litellm" not in sys.modules


def test_litellm_environment_excludes_credentials_and_endpoints(monkeypatch, tmp_path):
    monkeypatch.setenv("OUTSIDE_PROVIDER_TOKEN", "workshop")
    monkeypatch.setenv("HTTPS_PROXY", "workshop")
    env = converter_environment(tmp_path)
    assert "HTTPS_PROXY" not in env and "OUTSIDE_PROVIDER_TOKEN" not in env
    assert env["LITELLM_OFFLINE_MODE"] == "true"
    if os.environ.get("EAIEF_TEST_REQUIRE_LITELLM") == "1":
        assert find_spec("litellm") is not None, "The required optional distribution is absent."


if os.environ.get("EAIEF_TEST_REQUIRE_LITELLM") == "1":

    def test_litellm_cold_import_and_first_use_under_native_guard(tmp_path):
        assert sys.platform.startswith("linux") and find_spec("litellm") is not None
        probe = Path(__file__).with_name("probes") / "litellm_offline.py"
        env = converter_environment(tmp_path) | {"TMPDIR": str(tmp_path)}

        def run(mode):
            return subprocess.run(
                [sys.executable, "-I", str(probe), mode],
                input=b"".join(
                    json.dumps(frame).encode() + b"\n"
                    for frame in [
                        {"operation": "request", "data": EXCHANGE["request"]},
                        {"operation": "frame", "data": ollama.CHAT["response"], "state": []},
                    ]
                ),
                env=env,
                cwd=tmp_path,
                capture_output=True,
                timeout=35,
                check=False,
            )

        assert run("control").returncode == -signal.SIGSYS
        ok = run("conversion")
        assert ok.returncode == 0
        native, interpreted = map(json.loads, ok.stdout.splitlines())
        assert native["value"] == ollama.CHAT["request"]
        assert interpreted["value"]["choices"][0]["delta"]["content"] == "Four cases."

    @pytest.mark.anyio
    async def test_litellm_interrupted_conversion_cannot_deliver_another_callers_reply(
        monkeypatch, request
    ):
        import asyncio

        from eaief.adapters.http import HTTPBudget, HTTPTimeout
        from eaief.adapters.models.litellm import prepare_litellm
        from tests.providers.clock import ManualTime

        def frame(text):
            data = EXCHANGE["request"] | {"messages": [{"role": "user", "content": text}]}
            return json.dumps({"operation": "request", "data": data}).encode()

        raw, delivered = [], []

        async def run_case(converter, mode):
            entered, release = asyncio.Event(), asyncio.Event()
            timer = ManualTime()
            receive = converter._read.receive_until

            async def paused(*args):
                entered.set()
                await release.wait()
                return await receive(*args)

            async def first():
                with HTTPBudget(5, timer.clock).limit():
                    return await converter.convert(frame("First " + mode))

            with monkeypatch.context() as patch:
                patch.setattr(converter._read, "receive_until", paused)
                interrupted = asyncio.create_task(first())
                await entered.wait()
                if mode == "cancel":
                    interrupted.cancel()
                    error = asyncio.CancelledError
                else:
                    timer.advance(5)
                    error = HTTPTimeout
                with pytest.raises(error):
                    await interrupted
                assert converter.process.returncode is None
                following = asyncio.create_task(converter.convert(frame("Second " + mode)))
                release.set()
                text = json.loads(await following)["value"]["messages"][0]["content"]
                assert text == "Second " + mode
                raw.append({"first": "First " + mode, "second": "Second " + mode})
                delivered.append({"first": error.__name__, "second": text, "worker": "same"})

        async with prepare_litellm(35) as converter:
            for mode in ("cancel", "deadline"):
                await run_case(converter, mode)
        assert converter.process.returncode is not None
        request.node.user_properties.extend(
            [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
        )

    @pytest.mark.anyio
    @pytest.mark.parametrize("name", ["litellm"])
    async def test_litellm_native_stub_checks_wire_and_committed_reservation(
        world, monkeypatch, request, name, prepared_litellm, caplog
    ):
        from functools import partial

        from eaief.kernel.errors import DeliveryFailed
        from tests.contract.test_model_observation_recovery import Writes
        from tests.policy.examples import permit
        from tests.providers.credentials import assert_redacted
        from tests.providers.peer import single_connection

        dest, keys, writes = world.target(prefix="dst"), Keys(), Writes(monkeypatch)
        await world.install(permit("*"), destinations={dest.id: "public"})
        endpoints = []
        capture = False

        def observe(event, args):
            if capture and event == "socket.connect" and isinstance(args[1], tuple):
                endpoints.append(tuple(args[1][:2]))

        sys.addaudithook(observe)
        for stream in (False, True):
            req = model_request(output_schema={"type": "integer"}, stream=stream)
            native = ollama.CHAT["request"] | {"stream": stream, "format": {"type": "integer"}}
            for backend in (name, "openai-compatible", name):
                ctx, received, chunks = world.request(), [], []
                expected = backend == name

                serve = partial(
                    ollama.serve_structured,
                    store=world.database.store,
                    ctx=ctx,
                    observations=writes.changes,
                    native=native,
                    stream=stream,
                    received=received,
                    keys=keys,
                )

                before = len(endpoints)
                problem = None
                async with single_connection(serve) as port:
                    model = messages.provider(
                        world,
                        dest,
                        f"http://127.0.0.1:{port}/api/chat",
                        keys,
                        backend,
                        prepared_litellm,
                    )
                    capture = True
                    try:
                        result = await model.complete(ctx, req)
                        if stream:
                            async for chunk in result:
                                chunks.append(chunk)
                        else:
                            chunks.append(result)
                    except DeliveryFailed as error:
                        problem = error
                    finally:
                        capture = False
                assert endpoints[before:] == [("127.0.0.1", port)] and len(received) == 1
                row = await model.readback(ctx, writes.changes[-1][0].id)
                assert len(row.call.attempts) == 1 and (problem is None) == expected
                assert (row.call.state == "completed") == expected
                if expected:
                    assert chunks[-1].final and "".join(v.text for v in chunks) == "4"
                    assert str(row.call.cost.amount) == "0.00600000000000000130"
                    assert (
                        row.call.prompt_tokens.count == 10 and row.call.completion_tokens.count == 3
                    )
                else:
                    assert not chunks and row.output is None
                await assert_redacted(keys, world, ctx, [row], caplog, problem)
                request.node.user_properties.extend(
                    [
                        (
                            "raw",
                            json.dumps(
                                {
                                    "backend": backend,
                                    "stream": stream,
                                    "native_wire": json.loads(received[0]),
                                    "connections": 1,
                                    "attempts": 1,
                                    "reservation_before_response": True,
                                }
                            ),
                        ),
                        (
                            "delivered",
                            json.dumps(
                                {
                                    "backend": backend,
                                    "stream": stream,
                                    "state": row.call.state,
                                    "final": bool(chunks and chunks[-1].final),
                                    "cost": str(row.call.cost.amount),
                                }
                            ),
                        ),
                    ]
                )

    @pytest.mark.anyio
    @pytest.mark.parametrize("name", ["litellm"])
    async def test_litellm_native_tools_and_usage_without_coercion(
        world, revisions, name, prepared_litellm
    ):
        from eaief.adapters.models.validation import InvalidModelOutput
        from eaief.kernel.canonical import canonical_json
        from tests.contract.test_model_streaming import Exchange, peer
        from tests.policy.examples import permit

        dest = world.target(prefix="dst")
        await world.install(permit("*"), destinations={dest.id: "public"})
        tool = revisions("cap") | dict(
            name="count_cases",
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
        req = model_request(tools=[tool])
        template = ollama.CHAT["response"]
        async with peer() as (url, raw, connections, replies):
            model = messages.provider(world, dest, url, Keys(), name, prepared_litellm)
            for count, key in (
                (4, None),
                (4, "native-workshop-key"),
                ("4", None),
                (4, False),
                (4, None),
            ):
                native = dict(template)
                del native["eval_count"]
                call = {"function": {"name": "count_cases", "arguments": {"count": count}}}
                if key is not None:
                    call["id"] = key
                native["message"] = {"role": "assistant", "content": "", "tool_calls": [call]}
                replies.append(Exchange(parts=(canonical_json(native),), media="application/json"))
                ctx = world.request()
                if isinstance(count, str) or key is False:
                    with pytest.raises(InvalidModelOutput):
                        await model.complete(ctx, req)
                else:
                    result = await model.complete(ctx, req)
                    delivered = result.tool_calls[0].unpack()
                    assert delivered == {
                        "name": "count_cases",
                        "id": key or "call-0",
                        "arguments": {"count": 4},
                    }
                    row = await model.readback(ctx, result.observation.id)
                    assert (
                        row.call.prompt_tokens.count == 10
                        and row.call.prompt_tokens.basis == "actual"
                    )
                    assert row.call.completion_tokens.count is None and row.call.cost.amount is None
            reply = template | {"message": template["message"] | {"tool_calls": []}}
            replies.append(Exchange(parts=(canonical_json(reply),), media="application/json"))
            empty = await model.complete(world.request(), model_request())
            assert empty.final and empty.text == "Four cases." and empty.tool_calls == ()
            assert len(raw) == len(connections) == 6


def test_litellm_conversion_retains_only_strictly_matching_fields():
    from eaief.adapters.models.ollama import matches_request

    native = ollama.CHAT["request"]
    for wrong in (
        native | {"stream": 0},
        native | {"options": {"seed": 7}},
        native | {"messages": []},
        native | {"model": "other"},
    ):
        assert not matches_request(EXCHANGE["request"], wrong)
    assert matches_request(EXCHANGE["request"], native)


@pytest.mark.anyio
async def test_converter_startup_refusal_and_owned_resources(tmp_path, monkeypatch):
    """Exercise process ownership on a synthetic protocol peer, even in a core-only install."""
    import anyio

    from eaief.adapters.http import HTTPTimeout
    from eaief.adapters.models.litellm import prepare_litellm
    from eaief.kernel.errors import DeliveryFailed
    from tests.providers.clock import ManualTime

    monkeypatch.setattr("eaief.adapters.models.litellm.find_spec", lambda _: object())
    open_process = anyio.open_process
    paths = []
    handles = []
    timer = ManualTime()
    mode = "ok"

    async def launch(_command, **options):
        paths.append(options["cwd"])
        if mode == "oserror":
            raise OSError("Synthetic process failure.")
        script = (
            "import sys\n"
            "sys.stdout.buffer.write(b'ready\\n')\n"
            "sys.stdout.buffer.flush()\n"
            "for line in sys.stdin.buffer:\n"
            "    sys.stdout.buffer.write(line); sys.stdout.buffer.flush()\n"
        )
        if mode == "bad":
            script = "print('unavailable',flush=True)"
        if mode == "crlf":
            script = "import sys\nsys.stdout.buffer.write(b'ready\\r\\n')"
        if mode == "eof":
            script = "pass"
        process = await open_process([sys.executable, "-I", "-c", script], **options)
        handles.append(process)
        if mode == "timeout":
            timer.advance(5)
        return process

    monkeypatch.setattr(anyio, "open_process", launch)
    with pytest.raises(ConfigurationError):
        async with prepare_litellm(0):
            pytest.fail("Invalid startup limit was accepted.")
    for mode in ("ok", "oserror", "bad", "crlf", "eof", "timeout", "ok"):
        if mode == "ok":
            async with prepare_litellm(4, clock=timer.clock) as converter:
                assert paths[-1].is_dir()
                assert (
                    await converter.convert(b'{"text":"Four cases."}') == '{"text":"Four cases."}'
                )
        else:
            problem = HTTPTimeout if mode == "timeout" else DeliveryFailed
            with pytest.raises(problem):
                async with prepare_litellm(4, clock=timer.clock):
                    pytest.fail("The caller received an unavailable converter.")
        assert not paths[-1].exists()
        assert all(proc.returncode is not None for proc in handles)


@pytest.mark.anyio
async def test_litellm_replay_extension_preserves_scripted_tool_input(world):
    from eaief.adapters.models.scripted import ScriptedExchanges
    from eaief.kernel.errors import InvalidValue
    from eaief.model import ModelInputRecord
    from eaief.ports import transaction
    from tests.contract.test_scripted_provider import provider, revision
    from tests.policy.examples import permit

    dest = world.target(prefix="dst")
    await world.install(permit("*"), destinations={dest.id: "public"})
    req = model_request(messages=[{"role": "tool", "content": "Four cases."}])
    other = model_request(messages=[{"role": "tool", "content": "Five cases."}])
    original = provider(world, dest, revision((req, [{"text": "Recorded."}])))
    ctx = world.request()
    result = await original.complete(ctx, req)
    row = await original.readback(ctx, result.observation.id)
    async with transaction(world.database.store, ctx, False) as unit:
        source = await (await unit.repository(ModelInputRecord)).get(row.input_record)
    with pytest.raises(InvalidValue):
        ScriptedExchanges.replay(2, [(other, source, row)])
    replay = ScriptedExchanges.replay(2, [(req, source, row)])
    player = provider(world, dest, replay)
    assert (await player.complete(world.request(), req)).text == result.text == "Recorded."


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["hung", "died"])
async def test_litellm_unavailable_translator_and_replacement(fault, world, monkeypatch, request):
    import asyncio

    import anyio

    from eaief.adapters.models.litellm import TranslatorUnavailable, prepare_litellm
    from tests.providers.clock import ManualTime

    monkeypatch.setattr("eaief.adapters.models.litellm.find_spec", lambda _: object())
    open_process = anyio.open_process
    mode = fault
    timer = ManualTime()
    dest = world.target(prefix="dst")

    async def launch(_command, **options):
        script = (
            "import sys\n"
            "sys.stdout.buffer.write(b'ready\\n')\n"
            "sys.stdout.buffer.flush()\n"
            "for line in sys.stdin.buffer:\n"
        )
        if mode == "hung":
            script += "    sys.stdin.buffer.read()\n"
        elif mode == "died":
            script += "    sys.exit(1)\n"
        else:
            script += "    sys.stdout.buffer.write(line); sys.stdout.buffer.flush()\n"
        return await open_process([sys.executable, "-I", "-c", script], **options)

    monkeypatch.setattr(anyio, "open_process", launch)
    with pytest.raises(ConfigurationError, match="frame timeout"):
        async with prepare_litellm(4, frame_timeout=0):
            pytest.fail("Invalid worker deadline was accepted.")
    async with prepare_litellm(4, frame_timeout=2, clock=timer.clock) as failed:
        provider = messages.provider(
            world, dest, "http://127.0.0.1:1/fixture", Keys(), "litellm", failed
        )
        entered = asyncio.Event()
        receive = failed._read.receive_until

        async def observe(*args):
            entered.set()
            return await receive(*args)

        monkeypatch.setattr(failed._read, "receive_until", observe)
        task = asyncio.create_task(failed.convert(b"first"))
        await entered.wait()
        if fault == "hung":
            timer.advance(2)
        with pytest.raises(TranslatorUnavailable) as problem:
            await task
        assert failed.process.returncode is not None and not failed.available
        assert not (await provider.capabilities(world.ctx)).capabilities
        with pytest.raises(TranslatorUnavailable):
            await provider.complete(world.ctx, model_request())
        mode = "healthy"
        async with prepare_litellm(4, frame_timeout=2, clock=timer.clock) as replacement:
            restored = messages.provider(
                world, dest, "http://127.0.0.1:1/fixture", Keys(), "litellm", replacement
            )
            assert "completion" in (await restored.capabilities(world.ctx)).capabilities
            assert await replacement.convert(b"second") == "second"
    request.node.user_properties.extend(
        [
            (
                "raw",
                json.dumps(
                    {
                        "fault": fault,
                        "worker_returncode": failed.process.returncode,
                        "clock": timer.now,
                    }
                ),
            ),
            (
                "delivered",
                json.dumps({"problem": problem.value.problem_details(), "replacement": "second"}),
            ),
        ]
    )
