"""Run the public kit with real bound methods and local transport instruments."""

import copy
import json
import pickle
import sqlite3
from contextlib import asynccontextmanager, closing
from dataclasses import replace
from datetime import timedelta
from importlib.util import find_spec

import anyio
import pytest
from pydantic import SecretStr

from eaief.adapters.http import HTTPPost
from eaief.adapters.tools.base import PythonTool, arguments
from eaief.adapters.tools.http import HTTPTool
from eaief.adapters.tools.mcp import MCPTool
from eaief.adapters.tools.sql import SQLTool
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import discover_plugins
from eaief.model import Receipt
from eaief.ports.testing.tools import check_tool, check_tool_authority
from eaief.ports.tool_dispatch import (
    ToolDeadlineExceeded,
    ToolGrant,
    ToolHandoff,
    ToolObservationUnavailable,
    ToolOutcomeUnknown,
    ToolUnsupported,
    _dispatch_scope,
)
from eaief.services.execution.dispatch import TransferGate
from eaief.services.execution.journal import execution_ref
from tests.fixtures.workshop_tool.workshop_tool import configured_tool
from tests.simulators.actions.remote import Remote
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("WP12-A8"),
    pytest.mark.case("tool-kit"),
]
METHODS = ("submit", "status", "readback", "cancel", "compensate")


class FixtureGate:
    """The kit's local host, supplying the same one-use payload to each target."""

    def __init__(self, hand, clock):
        self.hand = hand
        self.grant = ToolGrant()
        self.clock = clock

    @asynccontextmanager
    async def open(self, grant, context, method, execution, intent, fence):
        assert self.grant is grant
        self.grant = None
        if self.hand.deadline <= self.clock.now():
            raise ToolDeadlineExceeded()
        yield self.hand


async def authority(tool, context, hand, counter, cap):
    # Use the production gate up to its durable-read boundary. None of these
    # invocations may even reach that read, let alone the independent target.
    for method in METHODS:
        gate = TransferGate(
            None,
            context,
            type("Lease", (), {"fence": hand.fence})(),
            cap,
            method,
            hand.execution,
            hand.intent,
            hand.deadline,
            hand.credentials,
        )
        gate.task = anyio.get_current_task().id
        peer = TransferGate(
            None,
            context,
            gate.lease,
            cap,
            method,
            hand.execution,
            hand.intent,
            hand.deadline,
            hand.credentials,
        )

        def invoke(grant, other=False, method=method, gate=gate):
            bound = tool if grant is None else tool.bind(grant)
            ref = execution_ref(hand.execution)
            if method == "submit":
                intent = (
                    changed(hand.intent, idempotency_key="another request")
                    if other
                    else hand.intent
                )
                return bound.submit(context, intent, hand.fence)
            if method == "compensate":
                return bound.compensate(
                    context, ref if other else hand.execution.compensates, hand.intent
                )
            return getattr(bound, method)(context, replace(ref, revision=99) if other else ref)

        async def wrong_phase(gate=gate, invoke=invoke):
            before = gate.payload
            gate.payload = replace(before, phase="cancel" if before.phase == "submit" else "submit")
            try:
                await invoke(gate.grant)
            finally:
                gate.payload = before

        async def spent(gate=gate, invoke=invoke):
            gate.spent = True
            try:
                await invoke(gate.grant)
            finally:
                gate.spent = False

        with _dispatch_scope(gate):
            await check_tool_authority(
                {
                    "unbound": lambda invoke=invoke: invoke(None),
                    "hand-built": lambda invoke=invoke: invoke(ToolGrant()),
                    "spent": spent,
                    "another-broker": lambda invoke=invoke, peer=peer: invoke(peer.grant),
                    "copied": lambda invoke=invoke, gate=gate: invoke(copy.copy(gate.grant)),
                    "unpickled": lambda invoke=invoke, gate=gate: invoke(
                        pickle.loads(pickle.dumps(gate.grant))
                    ),
                    "another-phase": wrong_phase,
                    "another-execution": lambda invoke=invoke, gate=gate: invoke(gate.grant, True),
                },
                counter,
            )


@pytest.mark.parametrize(
    "name",
    [
        "python",
        "http",
        "sql",
        "sample",
        pytest.param("mcp", marks=pytest.mark.skipif(find_spec("mcp") is None, reason="MCP extra")),
    ],
)
async def test_installed_tool_kit(world, tmp_path, monkeypatch, caplog, name):
    s = await scenario(
        world,
        tmp_path / "instrument",
        approval=False,
        operations=("status", "readback"),
        idempotent=True,
    )
    cap = s.case.registry.tool(s.case.ref("adapter", s.case.manifest)).capability
    row = s.queued
    clock = world.database.clock
    receipt = Receipt(
        **s.case.ex.envelope("rcp"),
        execution=execution_ref(row),
        observed_at=clock.now(),
        effect_digest=s.intent.expected_effect,
        evidence=(s.instrument.evidence,),
    )
    key = row.idempotency_key
    calls = []
    effects = set()
    secret = "synthetic kit credential"
    credentials = {"token": SecretStr(secret)}
    state = "ready"

    def reply(operation, params, fields):
        calls.append((fields["key"], fields["fence"]))
        if operation in ("submit", "observe"):
            effects.add(fields["key"])
            return None if state == "ambiguous" else "Recorded"
        if state.startswith("unknown"):
            return None
        return receipt.model_dump(mode="json") if operation == "readback" else "Known"

    def count():
        return len(calls)

    def total():
        return len(effects)

    async def transfer(hand):
        return reply(hand.phase, hand.intent.parameters.unpack(), arguments(hand))

    operations = ("submit", "readback", "status")
    plugins = discover_plugins("eaief.tools")
    if name == "sample":

        async def exchange(hand):
            if hand.phase in ("cancel", "compensate"):
                raise ToolUnsupported()
            if await transfer(hand) is None:
                raise ToolOutcomeUnknown()
            return changed(hand.execution, state="business_completed", output={"value": "Recorded"})

        async def observe(hand):
            if await transfer(hand) is None:
                raise ToolObservationUnavailable()
            return receipt

        tool = configured_tool(cap, exchange, observe)
    elif name == "python":
        tool = PythonTool(descriptor=cap, operations=dict.fromkeys(operations, transfer))
    elif name == "http":

        async def post(self, body, headers):
            payload = json.loads(body)
            assert headers["X-Key"] == payload["key"] and headers["X-Fence"] == str(
                payload["fence"]
            )
            assert headers["Authorization"] == secret
            value = reply(self.url.split("/")[-1], payload["parameters"], payload)
            return (302, b"") if state == "ambiguous" else (200, json.dumps(value).encode())

        monkeypatch.setattr(HTTPPost, "post", post)
        tool = plugins[name].factory(
            dict(
                descriptor=cap.model_dump(mode="json"),
                endpoints={op: "https://workshop.example/" + op for op in operations},
                allow_hosts=["workshop.example"],
                key_header="X-Key",
                fence_header="X-Fence",
                credential_header="Authorization",
            )
        )
        assert isinstance(tool, HTTPTool)
    elif name == "sql":
        path = tmp_path / "external.db"
        secret = "sqlite+aiosqlite:///" + str(path)
        credentials = {"database": SecretStr(secret)}
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
            CREATE TABLE effects(k PRIMARY KEY, fence, parameters);
            CREATE TABLE replies(phase PRIMARY KEY, result);
            CREATE TABLE calls(k, fence);
            CREATE TRIGGER record_attempt BEFORE INSERT ON effects BEGIN
            INSERT INTO calls VALUES (NEW.k, NEW.fence);
            END;
            """)
            db.execute("INSERT INTO replies VALUES ('submit',?)", (json.dumps("Recorded"),))
            db.execute("INSERT INTO replies VALUES ('readback',?)", (receipt.model_dump_json(),))

        def query(sql):
            with closing(sqlite3.connect(path)) as db:
                return db.execute(sql).fetchall()

        def total():
            return len(query("SELECT k FROM effects"))

        def count():
            return len(query("SELECT k FROM calls"))

        statements = {
            "submit": """INSERT INTO effects VALUES (:key,:fence,:parameters)
            ON CONFLICT(k) DO UPDATE SET fence=:fence RETURNING (SELECT result FROM replies WHERE phase='submit')""",
            **{
                op: "SELECT result FROM replies JOIN effects ON k=:key AND fence=:fence WHERE phase='"
                + op
                + "'"
                for op in ("readback", "status")
            },
        }
        settings = dict(
            descriptor=cap.model_dump(mode="json"),
            store_database=str(tmp_path / "store.db"),
            target_database=str(path),
            statements=statements,
        )
        tool = plugins[name].factory(settings)
        assert isinstance(tool, SQLTool)
        for bad in (
            dict(target_database=settings["store_database"]),
            dict(statements=statements | {"submit": "SELECT :key,:fence; SELECT 1"}),
        ):
            with pytest.raises(ConfigurationError):
                plugins[name].factory(settings | bad)
    else:
        remote = Remote(cap, clock, reply=reply)
        tool = MCPTool(
            descriptor=cap,
            connect=remote.connect,
            names={"submit": "observe", "readback": "readback", "status": "status"},
            byte_limit=4096,
            page_limit=1,
        )
    intent = (await s.broker._subject(world.request(), row.intent)).intent
    hand = ToolHandoff(
        "submit",
        row,
        intent,
        intent.action_digest,
        key,
        row.fence,
        clock.now() + timedelta(seconds=2),
        credentials,
    )
    await authority(tool, world.ctx, hand, count, cap)
    assert not count()

    async def invoke(case):
        nonlocal state
        state = case
        phase = {
            "unknown-status": "status",
            "unknown-readback": "readback",
            "repeat": "submit",
            "ambiguous": "submit",
            "deadline": "submit",
        }.get(case, case)
        if name == "sql" and case == "ambiguous":
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("DELETE FROM replies")
        gate = FixtureGate(
            replace(
                hand, phase=phase, deadline=clock.now() if case == "deadline" else hand.deadline
            ),
            clock,
        )
        bound = tool.bind(gate.grant)
        with _dispatch_scope(gate):
            if phase == "submit":
                return await bound.submit(world.ctx, intent, row.fence)
            if phase == "compensate":
                return await bound.compensate(world.ctx, execution_ref(row), intent)
            return await getattr(bound, phase)(world.ctx, execution_ref(row))

    def records():
        return tuple(query("SELECT k,fence FROM calls") if name == "sql" else calls)

    await check_tool(
        tool,
        world.ctx,
        cap,
        invoke,
        records,
        total,
        key=key,
        fence=row.fence,
        secret=secret,
        logs=lambda: caplog.text,
    )
    if name == "sql":
        assert query("SELECT parameters FROM effects") == [('{"reading":4}',)]
