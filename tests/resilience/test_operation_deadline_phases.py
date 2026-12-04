"""Non-change operation deadlines report the same bounded, opaque diagnostic."""

import asyncio
import json
from dataclasses import replace

import pytest

from eaief.kernel.errors import OperationTimeout
from eaief.services.admin import OfflineRecovery, generate_key
from eaief.services.catalog import Catalogue, resolution
from eaief.services.sources import Sources
from tests.policy.examples import permit
from tests.resilience.admin_commit import expiry_at

pytestmark = [pytest.mark.anyio, pytest.mark.resilience]


@pytest.mark.parametrize("path", ["bootstrap", "recovery", "catalogue"])
async def test_operation_deadline_reports_reached_phase(world, monkeypatch, caplog, path):
    ctx = world.request()
    registration = generate_key().registration
    if path == "catalogue":
        await world.install(permit("catalogue.resolve"))
        loop = asyncio.get_running_loop()
        clock = loop.time

        async def blocked(*_args):
            monkeypatch.setattr(loop, "time", lambda: clock() + world.service.timeout + 1)
            await asyncio.Future()

        monkeypatch.setattr(resolution, "audience", blocked)
        now = world.database.clock.now()
        call = Catalogue(Sources(world.service, {})).resolve(ctx, "archive", "name", now, now)
        expected = "authority"
    elif path == "bootstrap":
        call = world.identity.bootstrap(
            replace(ctx, tenant=world.service.ids.new("ten")),
            "Archive",
            "Curator",
            registration=registration,
        )
        expected = "operation"
    else:
        call = OfflineRecovery(world.service).recover(
            ctx.tenant, ctx.principal, "Curator", ctx.request_id, registration=registration
        )
        expected = "operation"
    namespace = {"bootstrap": "tenant", "recovery": "offline-recovery", "catalogue": "unused"}[path]
    with (
        expiry_at(monkeypatch, namespace, "before-commit", world.service.timeout),
        pytest.raises(OperationTimeout) as caught,
    ):
        await call
    (note,) = caught.value.__notes__
    name, payload = note.split(" ", 1)
    data = json.loads(payload)
    assert name == "eaief.policy.change.timeout" and data["phase"] == expected
    assert data["retries"] == 0 and data["exception_type"] == "TimeoutError"
    assert (
        expected in data["elapsed_seconds"]
        and sum(data["elapsed_seconds"].values()) >= world.service.timeout
    )
    recorded = [json.loads(r.getMessage()) for r in caplog.records if name in r.getMessage()]
    assert [p["attributes"] for p in recorded] == [data]
    assert caught.value.problem_details()["detail"] == "The administrative deadline expired."
