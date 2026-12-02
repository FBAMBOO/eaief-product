import json
import os
import shutil
import socket
import subprocess
from datetime import UTC, datetime
from importlib.resources import files

import anyio
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream

from eaief.adapters.http import Limits
from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.policy.cedar import CedarEngine
from eaief.adapters.policy.opa import OPAEngine
from eaief.kernel.clock import ControllableClock
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.ports.testing import policy_engine_kit
from tests.policy.portable import literal_property
from tests.storage.examples import context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.contract,
    pytest.mark.ac("WP04-A3"),
    pytest.mark.case("equivalent-decisions"),
]


@pytest.fixture
def policy_example():
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    ctx = context()
    return clock, ctx, Ref("task", IdGenerator(clock).new("tsk"), 1, ctx.tenant)


async def test_builtin_shared_decision_table(policy_example):
    clock, ctx, ref = policy_example
    await policy_engine_kit.check_behaviour(BuiltinEngine(clock), ctx, ref)


async def test_cedar_shared_decision_table(policy_example):
    if os.environ.get("EAIEF_TEST_REQUIRE_CEDAR") != "1":
        pytest.importorskip("cedarpy", reason="Install the cedar extra for native conformance.")
    clock, ctx, ref = policy_example
    adapter = CedarEngine(clock)
    await literal_property(clock, ctx, ref, adapter)
    await policy_engine_kit.check_behaviour(adapter, ctx, ref)


async def test_real_opa_shared_decision_table(policy_example):
    binary = os.environ.get("EAIEF_TEST_OPA") or shutil.which("opa")
    if not binary:
        if os.environ.get("EAIEF_TEST_REQUIRE_OPA") == "1":
            pytest.fail("The OPA integration job requires a real server executable.")
        pytest.skip("Set EAIEF_TEST_OPA or install opa for real-server conformance.")
    clock, ctx, ref = policy_example
    host = "127.0.0.1"
    with socket.socket() as reserved:
        reserved.bind((host, 0))
        port = reserved.getsockname()[1]
    module = str(files("eaief.adapters.policy").joinpath("decision.rego"))
    process = await anyio.open_process(
        [
            binary,
            "run",
            "--server",
            "--addr",
            f"{host}:{port}",
            "--log-level",
            "debug",
            "--skip-version-check",
            module,
        ],
        stderr=subprocess.STDOUT,
    )
    try:
        # The OPA runtime emits this diagnostic after creating its listeners.
        output = BufferedByteReceiveStream(process.stdout)
        with anyio.fail_after(15):
            while True:
                line = await output.receive_until(b"\n", max_bytes=65536)
                if json.loads(line).get("msg") == "Server initialized.":
                    break
        adapter = OPAEngine.server(
            clock,
            f"http://{host}:{port}/v1/data/eaief/policy/decision",
            frozenset({host}),
            Limits(),
            allow_http=True,
        )

        async def drain_logs():
            async for _ in process.stdout:
                pass

        async with anyio.create_task_group() as group:
            group.start_soon(drain_logs)
            await literal_property(clock, ctx, ref, adapter)
            await policy_engine_kit.check_behaviour(adapter, ctx, ref)
            group.cancel_scope.cancel()
    finally:
        if process.returncode is None:
            process.terminate()
        with anyio.fail_after(10):
            await process.aclose()


async def test_installed_policy_factories_validate_config_and_load_optional_binding_lazily(
    policy_example, monkeypatch
):
    from eaief.kernel.errors import ConfigurationError
    from eaief.kernel.plugins import discover_plugins

    factories = discover_plugins("eaief.policy")
    _clock, ctx, ref = policy_example
    await policy_engine_kit.check_behaviour(factories["builtin"].factory({}), ctx, ref)
    assert isinstance(
        factories["opa"].factory(
            {"url": "https://policy.example/decision", "hosts": ["policy.example"]}
        ),
        OPAEngine,
    )
    for name, config in (("builtin", {"unknown": "value"}), ("opa", {})):
        with pytest.raises(ConfigurationError):
            factories[name].factory(config)

    def unavailable(name):
        raise ImportError(name)

    monkeypatch.setattr("eaief.adapters.policy.cedar.import_module", unavailable)
    with pytest.raises(ConfigurationError, match="cedar extra"):
        factories["cedar"].factory({})


async def test_native_cedar_erroring_forbid_diagnostic_overrides_allow(policy_example, monkeypatch):
    if os.environ.get("EAIEF_TEST_REQUIRE_CEDAR") != "1":
        pytest.importorskip(
            "cedarpy", reason="Install the cedar extra for native diagnostic evidence."
        )
    from eaief.model import JsonObject, PolicyRequest
    from tests.policy.examples import permit

    clock, ctx, ref = policy_example
    engine = CedarEngine(clock)
    native = engine.binding.is_authorized
    raw = []
    faulty = True

    def observed(request, policy, entities):
        if faulty:
            policy = policy.with_added_str(
                'forbid(principal,action,resource) when { context.unavailable == "closed" };'
            )
        result = native(request, policy, entities)
        raw.append((result.allowed, bool(result.diagnostics.errors)))
        return result

    monkeypatch.setattr(engine.binding, "is_authorized", observed)
    await engine.load(
        ctx,
        JsonObject(
            {
                "rules": [permit("read")],
                "lattice": {"default": "public", "levels": {"public": []}},
                "destinations": {},
            }
        ),
    )
    request = PolicyRequest(action="read", resource=ref, attributes=JsonObject({}))
    assert (await engine.decide(ctx, request)).effect == "deny" and raw[-1] == (True, True)
    faulty = False
    assert (await engine.decide(ctx, request)).effect == "permit" and raw[-1] == (True, False)


async def test_documented_policy_example_accepts_supplied_tenant_and_enforces_obligation(
    policy_example,
):
    from dataclasses import replace
    from pathlib import Path

    from eaief.model import JsonObject, PolicyRequest
    from eaief.services.policy import load_bundle

    clock, ctx, _ = policy_example
    text = (Path(__file__).resolve().parents[2] / "docs/user/policy.md").read_text(encoding="utf-8")
    source = text.split("```yaml\n", 1)[1].split("\n```", 1)[0]
    ctx = replace(ctx, tenant="Another synthetic workshop", roles=frozenset({"reader"}))
    engine = BuiltinEngine(clock)
    await engine.load(ctx, load_bundle(source))
    ref = Ref("information", IdGenerator(clock).new("obj"), 1, ctx.tenant)
    for state, effect in (("draft", "deny"), ("published", "permit_with_obligations")):
        decision = await engine.decide(
            ctx,
            PolicyRequest(
                action="report.read", resource=ref, attributes=JsonObject({"state": state})
            ),
        )
        assert decision.effect == effect
        assert decision.obligations == (("mask",) if state == "published" else ())
