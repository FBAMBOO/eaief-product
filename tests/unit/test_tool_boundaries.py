"""Fixed installation data, no address changes, and the declared business refusal."""

import sqlite3
from contextlib import asynccontextmanager, closing
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from eaief.adapters.http import HTTPPost
from eaief.adapters.storage.connection import dispose_engine
from eaief.adapters.tools import mcp, plugins, sql
from eaief.adapters.tools.http import HTTPTool
from eaief.adapters.tools.sql import SQLTool
from eaief.kernel.errors import ConfigurationError, StorageError
from eaief.model import JsonObject
from eaief.ports.tool_dispatch import (
    ToolObservationUnavailable,
    ToolOutcomeUnknown,
    ToolTargetRefused,
)
from eaief.services.execution.discovery import DiscoveryFailure, SchemaGate
from tests.unit.test_governed_action_validation import descriptor, samples

__all__ = ["samples"]
pytestmark = [pytest.mark.unit, pytest.mark.anyio]


async def test_only_the_declared_refusal_is_definite(samples, monkeypatch):
    options = dict(
        descriptor=descriptor(samples, supported_operations=("status",)),
        endpoints={
            "submit": "https://workshop.example/record",
            "status": "https://workshop.example/status",
        },
        allow_hosts=frozenset({"workshop.example"}),
        key_header="X-Key",
        fence_header="X-Fence",
        credential_header="Authorization",
    )
    body = JsonObject({"refused": True})
    for change in ({"refusals": {"500": body}}, {"fence_header": "x-key"}, {"endpoints": {}}):
        with pytest.raises(ConfigurationError):
            HTTPTool(**(options | change))
    tool = HTTPTool(**options, refusals={"409": body})
    calls = []

    async def post(self, _, headers):
        calls.append(self.url)
        return response

    monkeypatch.setattr(HTTPPost, "post", post)
    hand = SimpleNamespace(
        phase="submit",
        idempotency_key="sample",
        fence=2,
        execution=SimpleNamespace(id="synthetic", revision=2),
        intent=SimpleNamespace(parameters=JsonObject({})),
        credentials={},
    )
    for candidate in ((302, b""), (500, b'{"refused":true}'), (409, b'{"refused":false}')):
        response = candidate
        with pytest.raises(ToolOutcomeUnknown):
            await tool._exchange(hand)
    response = 409, b'{"refused":true}'
    with pytest.raises(ToolTargetRefused) as refusal:
        await tool._exchange(hand)
    assert refusal.value.evidence.unpack() == {"status": 409, "body": body.unpack()}
    response = 404, b""
    hand.phase = "status"
    with pytest.raises(ToolObservationUnavailable):
        await tool._exchange(hand)
    assert calls == [options["endpoints"]["submit"]] * 4 + [options["endpoints"]["status"]]


async def test_sql_target_cannot_alias_store(tmp_path, samples):
    store = tmp_path / "storage.db"
    store.touch()
    target = tmp_path / "other.db"
    target.hardlink_to(store)
    tool = SQLTool(
        descriptor=descriptor(samples),
        store_database=str(store),
        target_database=str(target),
        statements={"submit": "SELECT :key, :fence"},
    )
    for path in (store, target):
        with pytest.raises(ToolOutcomeUnknown):
            await tool._exchange(
                SimpleNamespace(
                    credentials={"database": SecretStr("sqlite+aiosqlite:///" + str(path))}
                )
            )


@pytest.mark.parametrize("answered", [True, False])
async def test_a_target_that_does_not_close_leaves_the_outcome_uncertain(
    tmp_path, samples, monkeypatch, answered
):
    """320.5: a disposal over its bound is not reported as a known result. Control: in time, the
    same exchange returns the value of its committed statement."""
    target = tmp_path / "target.db"
    with closing(sqlite3.connect(target)) as setup, setup:
        setup.execute("CREATE TABLE calls (key, fence)")
    tool = SQLTool(
        descriptor=descriptor(samples),
        store_database=str(tmp_path / "store.db"),
        target_database=str(target),
        statements={
            "submit": "INSERT INTO calls VALUES (:key, :fence) RETURNING CAST(fence AS TEXT)"
        },
    )

    async def late(engine):
        await dispose_engine(engine)
        raise StorageError("The database connections did not close within the configured time.")

    if not answered:
        monkeypatch.setattr(sql, "dispose_engine", late)
    hand = SimpleNamespace(
        phase="submit",
        idempotency_key="sample",
        fence=2,
        execution=SimpleNamespace(id="synthetic", revision=2),
        intent=SimpleNamespace(parameters=JsonObject({})),
        credentials={"database": SecretStr("sqlite+aiosqlite:///" + str(target))},
    )
    if answered:
        assert await tool._exchange(hand) == 2
    else:
        with pytest.raises(ToolOutcomeUnknown):
            await tool._exchange(hand)
    with closing(sqlite3.connect(target)) as check:
        assert check.execute("SELECT fence FROM calls").fetchall() == [(2,)]


async def test_installed_connector_checks_complete_listing_and_deadline(samples, monkeypatch):
    cap = descriptor(samples)
    ctx = samples.ctx
    calls = []

    class Session:
        async def list_tools(self, params):
            calls.append(params.cursor)
            return SimpleNamespace(
                model_dump_json=lambda **kwargs: "{}",
                nextCursor=None if params.cursor else "next",
                tools=[]
                if not params.cursor
                else [
                    SimpleNamespace(
                        name="observe",
                        inputSchema=cap.input_schema.unpack(),
                        outputSchema=cap.output_schema.unpack(),
                    )
                ],
            )

    @asynccontextmanager
    async def connect(credentials, deadline):
        assert set(credentials) == {"reader"}
        yield Session()

    monkeypatch.setattr(
        mcp, "import_module", lambda _: SimpleNamespace(PaginatedRequestParams=SimpleNamespace)
    )
    monkeypatch.setattr(
        plugins, "entry_points", lambda **kwargs: [SimpleNamespace(load=lambda: connect)]
    )
    config = dict(
        descriptor=cap.model_dump(mode="json"),
        connector="local",
        names={"submit": "observe"},
        byte_limit=8,
        page_limit=2,
    )
    tool = plugins.mcp(config)
    clock = samples.clock

    async def check(seconds):
        return await SchemaGate(
            clock, ctx, clock.now() + timedelta(seconds=seconds), {"reader": SecretStr("synthetic")}
        ).check(tool, cap)

    with pytest.raises(DiscoveryFailure) as refused:
        await check(0)
    assert refused.value.detail.unpack()["discovery"]["reason"] == "late" and not calls
    assert (await check(1)).unpack()["discovery"]["matched"]
    assert calls == [None, "next"]
    with pytest.raises(ConfigurationError):
        plugins.mcp(config | {"names": {"submit": " "}})


async def test_installed_callable_cannot_return_its_read_credential(samples):
    from eaief.adapters.tools.base import PythonTool

    cap = descriptor(samples)
    with pytest.raises(ConfigurationError):
        PythonTool(descriptor=cap, operations={"submit": "runtime lookup"})

    async def return_value(hand):
        return answer

    hand = SimpleNamespace(phase="submit", credentials={"token": SecretStr('synthetic "phrase"')})
    tool = PythonTool(descriptor=cap, operations={"submit": return_value})
    answer = {"message": hand.credentials["token"].get_secret_value()}
    with pytest.raises(ToolOutcomeUnknown) as error:
        await tool._invoke(hand)
    assert "synthetic" not in str(error.value)
    answer = {"message": "Recorded"}
    assert await tool._invoke(hand) == answer


async def test_correlate_readback_with_the_exact_requested_revision(samples):
    from eaief.adapters.tools.base import PythonTool
    from eaief.kernel.canonical import digest
    from eaief.kernel.refs import Ref
    from eaief.model import Receipt

    async def exchange(hand):
        return candidate.model_dump(mode="json")

    tool = PythonTool(
        descriptor=descriptor(samples, supported_operations=("readback",)),
        operations={"submit": exchange, "readback": exchange},
    )
    row = SimpleNamespace(**samples.envelope("exe"))
    hand = SimpleNamespace(phase="readback", execution=row, credentials={})
    evidence = Ref("evidence", samples.ids.new("evd"), 1, row.tenant)

    def observation(revision, links):
        return Receipt(
            **samples.envelope("rcp"),
            execution=Ref("execution", row.id, revision, row.tenant),
            observed_at=samples.clock.now(),
            effect_digest=digest("Recorded"),
            evidence=links,
        )

    for revision, links in ((1, ()), (2, (evidence,))):
        candidate = observation(revision, links)
        with pytest.raises(ToolObservationUnavailable):
            await tool._receipt(hand)
    candidate = observation(1, (evidence,))
    assert await tool._receipt(hand) == candidate
