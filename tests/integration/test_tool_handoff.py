"""Use a real broker grant and independently count the instrument's transport calls."""

import asyncio
import copy
import logging
import pickle
from dataclasses import replace

import pytest
from pydantic import SecretStr

from eaief.kernel.errors import EAIEFError, OperationTimeout, PolicyDenied
from eaief.kernel.secrets import SecretReference
from eaief.model import JsonObject
from eaief.ports.testing.tools import check_tool_authority, check_tool_redaction
from eaief.ports.tool_dispatch import (
    ToolAuthorityError,
    ToolDeadlineExceeded,
    ToolFenceMismatch,
    ToolGrant,
    ToolObservationUnavailable,
    ToolOutcomeUnknown,
    ToolTargetRefused,
    ToolUnsupported,
    handoff,
)
from eaief.services.execution.journal import execution_ref
from tests.policy.examples import make_world
from tests.simulators.actions import SimulatedTool
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_brokers_only_accept_their_own_one_exchange_grant(world, tmp_path):
    first = await scenario(world, tmp_path / "first", approval=False)
    second = await scenario(await make_world(world.database), tmp_path / "second", approval=False)
    ready, release = asyncio.Event(), asyncio.Event()
    issued = []

    class Paused(SimulatedTool):
        async def submit(self, ctx, intent, fence):
            issued.append(self.grant)
            ready.set()
            await release.wait()
            return await super().submit(ctx, intent, fence)

    class Inspect(SimulatedTool):
        async def submit(self, ctx, intent, fence):
            def invoke(grant, *, method="submit", candidate=intent):
                return lambda: handoff(
                    grant, ctx, method, intent=candidate, fence=fence, transfer=self._transfer
                )

            saved = self.grant

            def calls():
                return len(second.instrument.calls(second.queued.id))

            result = await super().submit(ctx, intent, fence)
            # A spent grant is always refused. Exercise the other cases on a fresh
            # readback grant below, so spending cannot mask their individual checks.
            self.instrument.used = saved
            with pytest.raises(ToolAuthorityError):
                await invoke(saved)()
            assert calls() == 1
            return result

        async def readback(self, ctx, ref):
            def attempt(grant, method="readback", target=ref):
                return lambda: handoff(
                    grant, ctx, method, execution=target, transfer=self._transfer
                )

            await check_tool_authority(
                {
                    "unbound": attempt(None),
                    "hand-built": attempt(ToolGrant()),
                    "spent": attempt(self.instrument.used),
                    "copied": attempt(copy.copy(self.grant)),
                    "unpickled": attempt(pickle.loads(pickle.dumps(self.grant))),
                    "another-phase": attempt(self.grant, "cancel"),
                    "another-execution": attempt(self.grant, target=execution_ref(first.queued)),
                    "another-broker": attempt(issued[0]),
                },
                lambda: len(second.instrument.calls(second.queued.id)),
            )
            return await super().readback(ctx, ref)

    for s, cls in ((first, Paused), (second, Inspect)):
        ref = s.case.ref("adapter", s.case.manifest)
        s.case.registry.configured[ref] = cls(s.case.registry.tool(ref).capability, s.instrument)
    holding = asyncio.create_task(first.submit())
    try:
        await asyncio.wait_for(ready.wait(), 12)
        assert (await second.submit()).state == "verified"
        assert not first.instrument.calls(first.queued.id)
    finally:
        release.set()
        await holding


async def test_translated_transport_error_and_credentials_are_redacted(world, tmp_path, caplog):
    s = await scenario(world, tmp_path / "instrument", approval=False)
    value = "synthetic calibration phrase"

    class Provider:
        async def resolve(self, name):
            return SecretStr(value)

    route = replace(s.route, credentials={"session": SecretReference("instrument", "reading")})
    s.broker.routes[(s.case.cap, s.intent.target)] = route
    s.broker.secrets["instrument"] = Provider()
    checked = []

    async def interrupt(hand):
        assert hand.credentials["session"].get_secret_value() == value
        with pytest.raises(TypeError):
            hand.credentials["session"] = SecretStr("other")
        logger = logging.getLogger("workshop.tool")
        logger.warning("Beginning %s", hand)
        errors = (
            ToolAuthorityError(),
            ToolFenceMismatch(),
            ToolDeadlineExceeded(),
            ToolObservationUnavailable(),
            ToolOutcomeUnknown(),
            ToolTargetRefused(JsonObject({"message": value})),
            ToolUnsupported(),
        )
        for exc in errors:
            logger.warning("Result %s", exc)
        check_tool_redaction(hand, errors, tuple(x.getMessage() for x in caplog.records))
        assert isinstance(errors[0], EAIEFError) and not isinstance(errors[0], PolicyDenied)
        assert isinstance(errors[1], ToolAuthorityError) and isinstance(errors[2], OperationTimeout)
        checked.append(True)
        raise RuntimeError(value)

    s.instrument.before = interrupt
    row = await s.submit()
    assert checked == [True] and row.state == "unknown_effect"
    assert not s.instrument.calls(row.id)
    from sqlalchemy import select

    from eaief.adapters.storage.schema import action_indexes, audit_entries, outbox, revisions
    from eaief.ports import transaction

    async with transaction(world.database.store, world.ctx, write=False) as unit:
        for table in (revisions, *action_indexes.values(), audit_entries, outbox):
            rows = (await unit.scope.db.execute(select(table))).all()
            assert value not in repr(rows)
    assert value not in caplog.text


async def test_unbindable_installation_precedes_approval_consumption(world, tmp_path):
    from eaief.kernel.errors import InvalidPlugin

    s = await scenario(world, tmp_path / "instrument")
    for person in s.people[:2]:
        await s.cast_vote(person)
    ref = s.case.ref("adapter", s.case.manifest)
    cap = s.case.registry.tool(ref).capability
    s.case.registry.configured[ref] = object()
    with pytest.raises(InvalidPlugin):
        await s.case.registry.register(
            world.request(), s.case.registration(changed(cap, revision=2))
        )
    outcome = await s.submit()
    assert (outcome.state, outcome.reason) == ("failed_pre_submit", "descriptor_mismatch")
    from tests.integration.test_governed_replay import latest

    stopped = await latest(world, "execution-point-pre_submit_stopped", outcome.id)
    assert stopped.document.unpack()["error"] == "tool-unsupported"
    assert (
        await s.broker.approvals.current_request(world.request(), s.request)
    ).state == "approved"
    assert not s.instrument.calls(outcome.id)


async def test_only_invoking_task_can_start_a_transfer(world, tmp_path):
    s = await scenario(world, tmp_path / "instrument", approval=False)
    ref = s.case.ref("adapter", s.case.manifest)

    class Scheduled(SimulatedTool):
        async def submit(self, ctx, intent, fence):
            # A copied task context must never prolong a claim beyond its caller.
            with pytest.raises(ToolAuthorityError):
                await asyncio.create_task(super().submit(ctx, intent, fence))
            assert not s.instrument.calls(s.queued.id)
            return await super().submit(ctx, intent, fence)

    s.case.registry.configured[ref] = Scheduled(s.case.registry.tool(ref).capability, s.instrument)
    assert (await s.submit()).state == "verified"
    assert s.instrument.calls(s.queued.id) == [("submit",), ("readback",)]
