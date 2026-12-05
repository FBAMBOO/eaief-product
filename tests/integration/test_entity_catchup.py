"""Rebuild a tenant's pre-candidate catalogue under its own ordinary derivation authority."""

from dataclasses import replace

import pytest
from sqlalchemy import delete

from eaief.adapters.storage.schema import catalogue_indexes, security_state
from eaief.kernel.errors import ConfigurationError, PolicyDenied
from eaief.model import SufficiencyReport
from eaief.ports import transaction
from tests.catalog.examples import builtin_binding
from tests.integration.test_entity_candidates import entity, entity_task, keys, stored
from tests.oracles.entity_candidates import ENTITY_CASES
from tests.policy.examples import permit
from tests.requirements.examples import reasons, workshop
from tests.storage.examples import bind_admin

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-05", "AC-22"),
    pytest.mark.case("T-AC05-R"),
]


async def test_upgraded_registry_equals_fresh_for_the_same_witnesses(world):
    w = world
    catalog, gate_service = await workshop(w)
    commands = []
    for i, (status, covers, rule_scope, _, _, _) in enumerate(ENTITY_CASES):
        name, key = f"Plant {i}", f"plant-{i}"
        if status:
            await entity(w, catalog, name, key, status, covers)
        commands.append(
            await entity_task(w, gate_service, name, key, rule_scope, f"Identify plant {i}")
        )
    source = await entity(w, catalog, "Former plant", "former-key")
    original_time = catalog.later()
    catalog.later()
    binding = builtin_binding(w.ctx.tenant, "entity")
    successor = dict(
        subjects=["Former plant"],
        predicate="entity",
        status="final",
        valid_from=original_time.isoformat(),
        conclusion=dict(namespace="rail", local_key="replacement-key", display_name="Former plant"),
    )
    changed = await catalog.sources.configure(
        w.request(), source, catalog.configuration({"record": [successor]}), {}
    )
    await catalog.ingest(changed)
    await catalog.catalogue.derive(w.request(), changed, binding.type_key)
    historical = await entity_task(
        w, gate_service, "Former plant", "former-key", "matching", "Former plant"
    )
    now = catalog.later()
    fresh = [await stored(w, gate_service, cmd) for cmd in commands]
    prior = await gate_service.evaluate(
        w.request(), historical, as_of=original_time, known_at=original_time
    )
    closed = await stored(w, gate_service, historical)
    assert prior.decision == "ready" and await reasons(w, closed) == ("expired",)
    original_keys = [await keys(w, f"plant-{i}", now) for i in range(len(commands))]
    old_pointer = await keys(w, "former-key", original_time)
    # The two new projections are precisely what a tenant registered on main lacks.
    # Preserve all source bytes, recording times, revisions and authoritative identity rows.
    async with w.database.admin.begin() as db:
        await bind_admin(db, w.ctx)
        await db.execute(
            delete(catalogue_indexes["catalogue_records"]).filter_by(
                tenant=w.ctx.tenant, kind="gate-entity-candidate"
            )
        )
        await db.execute(
            delete(security_state).filter_by(
                tenant=w.ctx.tenant, namespace="catalogue-index", key="gate-entity-candidate"
            )
        )
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        reports_before = await (await unit.repository(SufficiencyReport)).list()
    viewer = w.target(prefix="pri")
    await w.identity.create_principal(w.request(), viewer, "Registry reader", ())
    await w.install(permit("gate.*"))
    with pytest.raises(PolicyDenied):
        await catalog.catalogue.catch_up_entity_candidates(
            replace(w.request(), principal=viewer.id), 2
        )
    await w.install(permit("*"))
    batch = 0
    while True:
        with pytest.raises(ConfigurationError, match="catch-up"):
            await gate_service.evaluate(w.request(), commands[0])
        async with transaction(w.database.store, w.ctx, write=False) as unit:
            assert await (await unit.repository(SufficiencyReport)).list() == reports_before
        ctx = w.request()
        complete = await catalog.catalogue.catch_up_entity_candidates(ctx, 2)
        assert await catalog.catalogue.catch_up_entity_candidates(ctx, 2) == complete
        batch += 1
        assert batch <= 5
        if complete:
            break
    assert batch > 1 and await catalog.catalogue.catch_up_entity_candidates(w.request(), 2)
    restored = [await stored(w, gate_service, cmd) for cmd in commands]
    assert restored == fresh
    assert [await keys(w, f"plant-{i}", now) for i in range(len(commands))] == original_keys
    assert await keys(w, "former-key", original_time) == old_pointer
    assert (
        await gate_service.evaluate(
            w.request(), historical, as_of=original_time, known_at=original_time
        )
    ) == prior
    assert await stored(w, gate_service, historical) == closed
    print(
        f"catch-up backend={w.database.name} batches={batch} matched_reports={len(restored)} historical={prior.decision} closed={await reasons(w, closed)}"
    )
