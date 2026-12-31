"""Populate the previous storage layout and rebuild its bounded context lookups."""

from dataclasses import replace

import pytest
from sqlalchemy import func, select

from eaief.adapters.storage.operations import migrate
from eaief.adapters.storage.schema import (
    action_indexes,
    delivery_indexes,
    knowledge_indexes,
    reference_links,
    workflow_indexes,
)
from eaief.kernel.canonical import canonical_json
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from tests.acceptance.test_context_lifecycle import build_s1
from tests.contract.test_model_observation_recovery import EXCHANGE, TEXT, provider, request
from tests.security.test_provider_transport import Keys, peer

pytestmark = [pytest.mark.anyio, pytest.mark.integration]


async def observed_pairs(w, case):
    packages = (context_ref(case.package), case.independent_package)
    tasks = (case.task, case.independent_task)
    observed = []
    async with peer() as (url, received, replies, connections):
        live = provider(w, case.context.destinations[case.adapter].resource, url, Keys())
        live.context_inputs = case.context
        for task, package in zip(tasks, packages, strict=True):
            replies.append((200, canonical_json(EXCHANGE["response"])))
            chunk = await live.complete_context(
                w.request(), task, case.gate.stage, case.adapter, package
            )
            assert chunk.text == TEXT
            record = (await live.readback(w.request(), chunk.observation.id)).input_record
            observed.append((record, chunk.observation))
        replies.append((200, canonical_json(EXCHANGE["response"])))
        direct = await live.complete(w.request(), request())
        assert direct.text == TEXT
        assert len(received) == len(connections) == 3
    return tasks, packages, observed


async def test_existing_packages_and_observations_keep_their_exact_lookups(
    world, tmp_path, monkeypatch
):
    w = world
    case = await build_s1(w, tmp_path, monkeypatch)
    tasks, packages, expected = await observed_pairs(w, case)

    async def check():
        async with transaction(w.database.store, w.ctx, False) as unit:
            data = await context_data(unit)
            for task, package, pair in zip(tasks, packages, expected, strict=True):
                assert await data.versions(task) == (package,)
                assert await data.inputs(package) == (pair,)
                assert pair[1].revision > 1
                assert await data.versions(replace(task, revision=task.revision + 1)) == ()
                assert await data.inputs(replace(package, revision=package.revision + 1)) == ()
            observation_rows = (
                select(func.count())
                .select_from(reference_links)
                .where(
                    reference_links.c.tenant == w.ctx.tenant,
                    reference_links.c.relation == "input-observation",
                )
            )
            assert await unit.scope.db.scalar(observation_rows) == sum(
                p[1].revision for p in expected
            )

    await check()
    # Recreate the 0008 layout, preserving every original wire row.
    async with w.database.admin.begin() as con:
        for name in (*knowledge_indexes, *workflow_indexes, *action_indexes, *delivery_indexes):
            await con.exec_driver_sql(f"DROP TABLE {name}")
        await con.exec_driver_sql("DROP TABLE context_reference_links")
        await con.exec_driver_sql("UPDATE alembic_version SET version_num = '0008'")
    assert "0013" in await migrate(w.database.admin, "upgrade")
    await check()
    assert "0013" in await migrate(w.database.admin, "upgrade")
    await check()
