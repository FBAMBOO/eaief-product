"""Current-authority, lineage and immutable evidence controls for governed actions."""

from dataclasses import asdict, replace

import pytest
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.exc import DBAPIError

from eaief.adapters.storage.schema import action_indexes, outbox
from eaief.kernel.canonical import digest
from eaief.kernel.errors import MissingRecord, PolicyDenied, StorageConflict, StorageIntegrity
from eaief.model import ActionIntent, Event, Execution, JsonObject
from eaief.model.state_machines import ExecutionState
from eaief.ports import transaction
from eaief.ports.action_storage import ActionLink, action_data
from tests.governed_actions import setup, validated
from tests.policy.examples import permit
from tests.storage.examples import changed

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def deny(world, action):
    await world.install(permit("*"), {"id": "withdrawn", "action": action, "effect": "forbid"})


async def latest(world, relation, owner):
    async with transaction(world.database.store, world.ctx, write=False) as u:
        return await (await action_data(u)).latest(relation, owner)


async def test_successor_names_exact_predecessor(world):
    c = await setup(world)
    head = await c.planning.propose(world.request(), c.proposed())
    for previous in (None, asdict(replace(head, id=c.ex.ids.new("pln")))):
        change = changed(c.plan, revision=2, previous=previous)
        with pytest.raises(StorageConflict):
            await c.planning.propose(world.request(), c.proposed(change))
        assert (await latest(world, "plan", c.task.id)).target == head
    successor = changed(c.plan, revision=2, previous=asdict(head))
    assert (await c.planning.propose(world.request(), c.proposed(successor))).revision == 2


@pytest.mark.parametrize("operation", ["plan", "intent"])
async def test_replay_rechecks_related_permissions(world, operation):
    c = await setup(world)
    await c.planning.install_profile(world.request(), c.profile, JsonObject({"checks": []}))
    if operation == "plan":
        invoke, make = c.planning.propose, c.proposed
    else:
        await c.planning.propose(world.request(), c.proposed())
        await c.planning.validate(world.request(), c.validation())
        intent = c.intent()
        invoke, make = c.admission.admit, lambda: c.execution(intent)
    ctx, cmd = world.request(), make()
    stored = await invoke(ctx, cmd)
    for name in ("task.read", "capability.use", "observations.record", "plan.read"):
        await deny(world, name)
        with pytest.raises(MissingRecord):
            await invoke(ctx, cmd)
        with pytest.raises(MissingRecord):
            await invoke(world.request(), make())
        await world.install(permit("*"))
        assert await invoke(ctx, cmd) == stored


async def test_stored_execution_requires_both_read_permissions(world):
    c = await validated(world)
    intent = c.intent()
    ctx, cmd = world.request(), c.execution(intent)
    admitted = await c.admission.admit(ctx, cmd)
    exe = Execution(
        **c.ex.envelope("exe"),
        intent=admitted,
        plan=intent.plan,
        decision=world.target("policy_decision", "pol"),
        approvals=(),
        state=ExecutionState.QUEUED,
        idempotency_key=intent.idempotency_key,
        fence=1,
    )
    target = c.ref("execution", exe)
    async with transaction(world.database.store, world.ctx) as u:
        await (await u.repository(Execution)).append(exe, 0)
        await (await action_data(u)).append(
            "intent-execution", admitted.id, ActionLink(1, target, JsonObject({}))
        )
    for name in ("execution.read", "intent.read"):
        assert await c.admission.admit(ctx, cmd) == target
        await deny(world, name)
        with pytest.raises(MissingRecord):
            await c.admission.admit(ctx, cmd)
        with pytest.raises(MissingRecord):
            await c.admission.admit(world.request(), c.execution(intent))
        await world.install(permit("*"))
        assert await c.admission.admit(world.request(), c.execution(intent)) == target


async def test_validate_superseded_head_preserves_current_validation_and_events(world):
    c = await validated(world)
    first = c.ref("plan", c.plan)
    second = changed(c.plan, revision=2, previous=asdict(first))
    head = await c.planning.propose(world.request(), c.proposed(second))
    established = await c.planning.validate(world.request(), c.validation(second))

    async def notices():
        async with transaction(world.database.store, world.ctx, write=False) as u:
            wires = (
                await u.scope.db.execute(
                    select(outbox.c.wire).where(outbox.c.tenant == world.ctx.tenant)
                )
            ).scalars()
            return {
                e.id
                for wire in wires
                if (e := Event.model_validate_json(wire)).type == "eaief.plan.validated.v1"
            }

    before = await notices()
    with pytest.raises(StorageConflict):
        await c.planning.validate(world.request(), c.validation(c.plan))
    assert (await latest(world, "plan-validation", digest(asdict(head)))).target == established
    assert len(before) == 2 and await notices() == before


async def test_invalid_action_link_withholds_admission(world):
    c = await validated(world)
    intent = c.intent()
    table = action_indexes["action_links"]
    async with transaction(world.database.store, world.ctx) as u:
        await u.scope.db.execute(
            insert(table).values(
                tenant=world.ctx.tenant,
                relation="intent-key",
                owner=intent.idempotency_key,
                sequence=1,
                kind="other_registered",
                identifier=intent.id,
                revision=1,
                document=b"{}",
                digest=digest("damaged fixture"),
            )
        )
    with pytest.raises(StorageIntegrity):
        await latest(world, "intent-key", intent.idempotency_key)
    with pytest.raises((PolicyDenied, StorageIntegrity)):
        await c.admission.admit(world.request(), c.execution(intent))
    async with transaction(world.database.store, world.ctx, write=False) as u:
        assert await (await u.repository(ActionIntent)).count() == 0
    assert (
        await c.admission.admit(
            world.request(), c.execution(c.intent(idempotency_key="fresh measurement"))
        )
    ).kind == "other_registered"


async def test_application_cannot_mutate_action_links(world):
    table = action_indexes["action_links"]
    link = ActionLink(1, world.target(), JsonObject({"reading": 1}))
    async with transaction(world.database.store, world.ctx) as u:
        await (await action_data(u)).append("sample", "measurement", link)
    row = (
        (table.c.tenant == world.ctx.tenant)
        & (table.c.relation == "sample")
        & (table.c.owner == "measurement")
    )
    statements = [update(table).where(row).values(document=b"{}"), delete(table).where(row)]
    if world.database.name == "sqlite":
        statements.append(
            text(
                "INSERT OR REPLACE INTO action_links SELECT * FROM action_links WHERE relation='sample'"
            )
        )
    for statement in statements:
        with pytest.raises(DBAPIError):
            async with transaction(world.database.store, world.ctx) as u:
                await u.scope.db.execute(statement)
        assert await latest(world, "sample", "measurement") == link
