"""Discovery precedes consumption and never inherits the effect authority."""

import copy
import pickle
from dataclasses import replace
from datetime import timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from eaief.adapters.storage.schema import action_indexes, audit_entries, outbox, revisions
from eaief.adapters.tools.mcp import MCPTool
from eaief.kernel.secrets import SecretReference
from eaief.model import Receipt
from eaief.ports import transaction
from eaief.ports.tool_dispatch import (
    DiscoveryGrant,
    ToolAuthorityError,
    ToolGrant,
    _discovery_scope,
)
from eaief.services.execution.discovery import SchemaGate
from eaief.services.execution.journal import execution_ref
from tests.acceptance.test_governed_execution_controls import assert_charges
from tests.integration.test_execution_recovery import reconcile
from tests.integration.test_governed_replay import latest
from tests.simulators.actions.remote import Remote
from tests.simulators.actions.scenario import scenario

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
]
READ = "synthetic read canary"
WRITE = "synthetic effect canary"


class Secrets:
    async def resolve(self, name):
        return SecretStr(READ if name == "read" else WRITE)


@pytest.mark.parametrize(
    "mode",
    [
        "matched",
        "mismatch",
        "absent",
        "late",
        "oversize",
        "pagination",
        "ambiguous",
        "unavailable",
        "egress",
        "budget",
    ],
)
async def test_discovery_precedes_approval(world, tmp_path, mode, caplog, monkeypatch):
    s = await scenario(world, tmp_path / "record", operations=())
    for person in s.people[:2]:
        await s.cast_vote(person)
    ref = s.case.ref("adapter", s.case.manifest)
    cap = s.case.registry.tool(ref).capability
    remote = Remote(monkeypatch, cap, world.database.clock, mode)
    adapter = MCPTool(
        descriptor=cap,
        connect=remote.connect,
        names={"submit": "observe"},
        byte_limit=2048,
        page_limit=2,
    )
    s.case.registry.configured[ref] = adapter
    s.broker.secrets["vault"] = Secrets()
    route = replace(
        s.route,
        credentials={"token": SecretReference("vault", "write")},
        read_credentials={"token": SecretReference("vault", "read")},
    )
    if mode == "egress":
        await world.install(*s.rules, destinations={s.route.destination.id: "public"})
    if mode == "budget":
        route = replace(
            route, charge=type(route.charge)(dimension="calls", unit="calls", value=101)
        )
    s.broker.routes[s.case.cap, s.intent.target] = route
    row = await s.submit()
    req = await s.broker.approvals.current_request(world.request(), s.request)
    if mode == "matched":
        assert req.state == "consumed" and len(remote.calls) == 1
        assert remote.calls[0][:2] == ("observe", {"reading": 4})
        assert remote.calls[0][2]["key"] == s.intent.idempotency_key
        assert remote.calls[0][2]["fence"] == row.fence
        assert row.output is not None, (
            row.state,
            row.reason,
            (await latest(world, "execution-point-submit_observed", row.id)).document,
        )
        assert row.output.unpack() == {"value": "Recorded", "untrusted": True}
        assert remote.sessions == [(READ,), (WRITE,)] and remote.listings == [None]
        await assert_charges(world, [1])
    else:
        assert row.state == "failed_pre_submit" and req.state == "approved"
        assert not remote.calls
        if mode in ("egress", "budget"):
            assert not remote.sessions and not remote.listings
            assert row.reason == mode + "_denied"
            await assert_charges(world, [])
            return
        assert row.reason == ("descriptor_mismatch" if mode == "mismatch" else "discovery_failed")
        assert remote.sessions == [(READ,)]
        assert remote.listings == ([None, "more"] if mode == "pagination" else [None])
        await assert_charges(world, [0])
    point = "submit_authorized" if mode == "matched" else "pre_submit_stopped"
    entry = await latest(world, "execution-point-" + point, row.id)
    info = entry.document.unpack()["discovery"]
    assert info["reason"] == mode
    assert info["matched"] == (mode == "matched")
    assert info["expected"].startswith("sha256:")
    assert (info["expected"] == info["observed"]) == (mode in ("matched", "late"))
    assert "reading" not in repr(info)
    async with transaction(world.database.store, world.ctx, write=False) as u:
        for table in (revisions, *action_indexes.values(), audit_entries, outbox):
            rows = (await u.scope.db.execute(select(table))).all()
            for value in (READ, WRITE):
                assert value not in repr(rows) + caplog.text + repr(row)


async def test_metadata_grant_is_distinct_single_use(world, tmp_path, monkeypatch, caplog):
    s = await scenario(world, tmp_path / "local", approval=False, operations=())
    cap = s.case.registry.tool(s.case.ref("adapter", s.case.manifest)).capability
    remote = Remote(monkeypatch, cap, world.database.clock)
    adapter = MCPTool(
        descriptor=cap,
        connect=remote.connect,
        names={"submit": "observe"},
        byte_limit=2048,
        page_limit=1,
    )
    clock = world.database.clock
    ctx = world.request()
    gate = SchemaGate(clock, ctx, clock.now() + timedelta(seconds=2), {"reader": SecretStr(READ)})
    import anyio

    gate.owner = anyio.get_current_task().id
    with _discovery_scope(gate):
        for grant in (
            None,
            DiscoveryGrant(),
            ToolGrant(),
            copy.copy(gate.grant),
            pickle.loads(pickle.dumps(gate.grant)),
        ):
            with pytest.raises(ToolAuthorityError):
                await adapter.discover(ctx, grant)
        with pytest.raises(ToolAuthorityError):
            await adapter.bind(gate.grant).submit(ctx, s.intent, 1)
        other = replace(ctx, request_id=ctx.request_id + "-other")
        with pytest.raises(ToolAuthorityError) as refused:
            await adapter.discover(other, gate.grant)
        assert READ not in repr(refused.value) + caplog.text
        assert not remote.sessions and not remote.listings and not gate.spent
        assert (await adapter.discover(ctx, gate.grant)).outcome == "found"
        with pytest.raises(ToolAuthorityError):
            await adapter.discover(ctx, gate.grant)
    assert remote.sessions == [(READ,)] and not remote.calls


@pytest.mark.parametrize("phase", ["readback", "cancel", "reconcile", "compensate"])
async def test_discovery_failure_does_not_settle(world, tmp_path, phase, monkeypatch):
    from eaief.model import RequestCompensation
    from tests.storage.examples import changed

    s = await scenario(
        world,
        tmp_path / "record",
        approval=False,
        idempotent=True,
        mode="normal" if phase == "compensate" else "lost_reply",
    )
    ref = s.case.ref("adapter", s.case.manifest)
    cap = s.case.registry.tool(ref).capability
    remote = Remote(monkeypatch, cap, world.database.clock, "mismatch")
    tool = MCPTool(
        descriptor=cap,
        connect=remote.connect,
        byte_limit=2048,
        page_limit=2,
        names={"submit": "observe", **{name: name for name in cap.supported_operations}},
    )
    if phase == "readback":
        remote.mode = "matched"

        def lose_schema(*args):
            remote.mode = "mismatch"
            return "Recorded"

        remote.reply = lose_schema
        s.case.registry.configured[ref] = tool
        result = await s.submit()
        assert result.state == "reconciling" and len(remote.calls) == 1
        assert await latest(world, "execution-point-reconcile_started", result.id)
        points = ["readback_observed"]
    else:
        row = await s.submit()
        s.case.registry.configured[ref] = tool
        if phase == "cancel":
            result = await s.broker.cancel(world.request(), execution_ref(row))
            assert result.state == row.state == "unknown_effect"
            points = ["cancel_observed"]
        elif phase == "reconcile":
            result = await s.broker.reconcile(world.request(), reconcile(s, row), replay=True)
            assert result.state == "reconciling"
            points = ["status_observed", "readback_observed", "replay_observed"]
        else:
            cmd = s.case.command(
                RequestCompensation,
                execution=execution_ref(row),
                compensation=changed(
                    s.intent, id=s.case.ex.ids.new("act"), idempotency_key="restore"
                ),
                reason="Restore observation",
            )
            result = await s.broker.compensation(world.request(), cmd)
            assert result.state == "queued"
            points = ["pre_submit_stopped"]
        assert not remote.calls
    for point in points:
        link = await latest(world, "execution-point-" + point, result.id)
        assert link.document.unpack()["discovery"]["reason"] == "mismatch"
    assert not await latest(world, "execution-receipt", result.id)


@pytest.mark.parametrize("sequence", ["outage", "recovery", "mixed"])
async def test_readback_discovery_counts_once(world, tmp_path, monkeypatch, sequence):
    s = await scenario(
        world, tmp_path / "record", approval=False, mode="lost_reply", operations=("readback",)
    )
    route = replace(s.route, observation_limit=3)
    s.broker.routes[s.case.cap, s.intent.target] = route
    row = await s.submit()
    assert row.state == "unknown_effect"
    ref = s.case.ref("adapter", s.case.manifest)
    cap = s.case.registry.tool(ref).capability
    clock = world.database.clock

    def reply(name, params, metadata):
        if sequence != "recovery":
            return None
        return Receipt(
            **s.case.ex.envelope("rcp"),
            execution=replace(execution_ref(row), revision=metadata["revision"]),
            observed_at=clock.now(),
            effect_digest=s.intent.expected_effect,
            evidence=(s.instrument.evidence,),
        ).model_dump(mode="json")

    remote = Remote(monkeypatch, cap, clock, "unavailable", reply)
    s.case.registry.configured[ref] = MCPTool(
        descriptor=cap,
        connect=remote.connect,
        names={"submit": "observe", "readback": "readback"},
        byte_limit=4096,
        page_limit=2,
    )
    count = 2 if sequence == "recovery" else route.observation_limit
    states = []
    for attempt in range(1, count + 1):
        available = sequence != "outage" and attempt == 2
        remote.mode = "matched" if available else "unavailable"
        row = await s.broker.reconcile(world.request(), reconcile(s, row))
        item = await latest(world, "execution-point-readback_observed", row.id)
        states.append((row.state.value, item.sequence, len(remote.calls)))
        assert item.sequence == attempt and len(remote.listings) == attempt
        if not available:
            assert item.document.unpack()["discovery"]["reason"] == "unavailable"
        if attempt < count:
            assert row.state == "reconciling", states
            assert not await latest(world, "execution-receipt", row.id)
    assert [call[0] for call in remote.calls] == ([] if sequence == "outage" else ["readback"])
    receipt = await latest(world, "execution-receipt", row.id)
    if sequence == "recovery":
        assert row.state == "verified" and receipt is not None, states
    else:
        assert (row.state, row.reason) == ("manual", "readback_unavailable"), states
        assert receipt is None
    assert await s.broker.reconcile(world.request(), reconcile(s, row)) == row
    assert len(remote.listings) == count
