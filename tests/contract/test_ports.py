import asyncio
import inspect
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import get_type_hints
from unittest.mock import create_autospec

import pytest

from eaief import ports
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.plugins import discover_plugins
from eaief.model import JsonObject, TelemetryPoint
from eaief.ports import testing
from tests.storage.examples import context

pytestmark = pytest.mark.contract
OPERATIONS = {
    "Store": "begin",
    "SourceConnector": "describe capabilities probe snapshot discover fetch search change_feed tombstones verify_acl health revoke close",
    "Parser": "supports parse",
    "Index": "upsert delete query rebuild",
    "Embedder": "describe embed",
    "ModelProvider": "capabilities count_tokens complete cancel",
    "Reranker": "rerank",
    "PolicyEngine": "decide explain load",
    "Tool": "describe submit status readback cancel compensate",
    "WorkflowEngine": "start signal query cancel resume",
    "ClaimVerifier": "extract assess",
    "SecretProvider": "resolve",
    "EventSink": "publish",
    "Telemetry": "span metric log",
    "Tokenizer": "count truncate",
}


def kit_name(port):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", port).lower() + "_kit"


@pytest.mark.parametrize("port", OPERATIONS)
def test_port_protocol_and_kit_check_async_surface_and_propagate_case_failures(port):
    protocol = getattr(ports, port)
    assert protocol._is_protocol
    expected = OPERATIONS[port].split()
    methods = dict(inspect.getmembers(protocol, inspect.iscoroutinefunction))
    assert set(methods) == set(expected)
    for method in methods.values():
        assert inspect.getdoc(method) and "return" in get_type_hints(method)
        assert "typing.Any" not in repr(get_type_hints(method))
    kit = getattr(testing, kit_name(port))
    fake = create_autospec(protocol, instance=True, spec_set=True)
    calls = []

    async def positive(adapter):
        assert adapter is fake
        calls.append("called")

    async def negative(adapter):
        raise AssertionError("case failed")

    asyncio.run(kit.run(fake, positive))
    assert calls == ["called"]
    with pytest.raises(AssertionError, match="case failed"):
        asyncio.run(kit.run(fake, negative))
    setattr(fake, expected[0], lambda: None)
    with pytest.raises(InvalidValue, match="asynchronous"):
        kit.check_surface(fake)

    async def wrong_signature(*, different):
        pass

    setattr(fake, expected[0], wrong_signature)
    with pytest.raises(InvalidValue, match="signature"):
        kit.check_surface(fake)


@pytest.mark.anyio
async def test_logging_telemetry_exports_only_the_supplied_point(caplog):
    factory = discover_plugins("eaief.telemetry")["logging"].factory
    with pytest.raises(ConfigurationError):
        factory({"unknown": True})
    adapter = factory({})
    testing.telemetry_kit.check_surface(adapter)
    point = TelemetryPoint(
        name="synthetic.measurement",
        time=datetime(2025, 1, 1, tzinfo=UTC),
        attributes=JsonObject({"phase": "reader"}),
        value=2,
    )
    ctx = context("private-workshop")
    with caplog.at_level(logging.INFO, logger="eaief.telemetry"):
        await adapter.span(ctx, point)
        await adapter.metric(ctx, point)
        await adapter.log(ctx, point)
    logs = [record for record in caplog.records if record.name == "eaief.telemetry"]
    assert [record.levelname for record in logs] == ["INFO", "INFO", "WARNING"]
    assert all(json.loads(record.getMessage()) == point.model_dump(mode="json") for record in logs)
    assert ctx.tenant not in caplog.text


def test_store_provides_transaction_scoped_repositories_and_coordination():
    for protocol, methods in (
        (ports.UnitOfWork, "repository outbox idempotency leases audit commit rollback"),
        (ports.SecurityUnit, "repository outbox idempotency leases audit security commit rollback"),
        (ports.Repository, "get append list count history"),
        (ports.Outbox, "append claim read acknowledge"),
        (ports.Idempotency, "lookup bind execute"),
        (ports.Leases, "acquire release"),
        (ports.AuditLog, "head append verify"),
        (ports.BlobStore, "put get"),
    ):
        assert protocol._is_protocol
        assert sorted(methods.split()) == [
            name for name, _ in inspect.getmembers(protocol, inspect.iscoroutinefunction)
        ]


def test_public_contracts_and_kits_are_documented():
    guide = (Path(__file__).resolve().parents[2] / "docs/user/domain-contracts.md").read_text(
        encoding="utf-8"
    )
    for port in OPERATIONS:
        assert f"`{port}`" in guide and f"`{kit_name(port)}`" in guide
    assert "eaief contracts export" in guide and "eaief contracts compare" in guide
    assert "sha256:" in guide and "PayloadRegistry" in guide and "MAPPING.md" in guide
