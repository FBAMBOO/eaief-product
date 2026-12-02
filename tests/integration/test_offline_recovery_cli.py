"""Exercise the installed recovery command against a migrated synthetic SQLite database."""

import json
import sys
import sysconfig
from pathlib import Path

import anyio
import pytest
from click.testing import CliRunner
from pydantic import SecretStr
from sqlalchemy.engine import URL

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate
from eaief.cli import main
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import PolicyDenied
from eaief.model import PolicyAuditRecord
from eaief.ports import transaction
from eaief.services.admin import Identity
from eaief.services.policy import Enforcement
from tests.storage.examples import context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP04-A5"),
    pytest.mark.case("offline-recovery-cli"),
]


async def test_operator_cli_restores_administration_and_replays_only_identifier(tmp_path):
    store_path = tmp_path / "workshop.sqlite"
    engine = database_engine(URL.create("sqlite", database=str(store_path)))
    clock = SystemClock()
    store = SQLStore(engine, clock)
    service = Enforcement(store, clock, lambda: BuiltinEngine(clock))
    identity = Identity(service)
    executable = Path(sysconfig.get_path("scripts")) / (
        "eaief.exe" if sys.platform == "win32" else "eaief"
    )
    ctx = context(service.ids.new("ten"), service.ids.new("pri"))
    target = service.ids.new("pri")
    args = [
        executable,
        "admin",
        "recover",
        "--database",
        store_path,
        "--tenant",
        ctx.tenant,
        "--principal",
        target,
        "--name",
        "Recovery curator",
        "--request-id",
        service.ids.new("req"),
    ]
    try:
        await migrate(engine, "upgrade")
        unknown = await anyio.run_process(args, check=False)
        assert unknown.returncode == 1 and not unknown.stdout
        assert json.loads(unknown.stderr)["type"] == "urn:eaief:problem:record-not-found"
        initial = await identity.bootstrap(ctx, "Workshop", "Curator", role="steward")
        with pytest.raises(PolicyDenied):
            await service.enforce(ctx, "admin.recover", initial.tenant)
        await identity.set_enabled(ctx, initial.tenant, False, acknowledge_lockout=True)
        issued = await anyio.run_process(args)
        # Keep the credential issuance at the installed process entry point. Invoke
        # the same command for replay in this process so coverage observes composition.
        replay = await anyio.to_thread.run_sync(
            CliRunner().invoke, main, [str(arg) for arg in args[1:]]
        )
        assert replay.exit_code == 0 and not issued.stderr and not replay.stderr
        result, public = json.loads(issued.stdout), json.loads(replay.stdout)
        assert set(result) == {"identifier", "key"} and public == {
            "identifier": result["identifier"]
        }
        restored = await identity.authenticate(
            ctx.tenant,
            SecretStr(result["key"]),
            purpose=ctx.purpose,
            request_id=ctx.request_id,
            trace_id=ctx.trace_id,
            control_mode=ctx.control_mode,
        )
        assert restored.principal == target and restored.roles == {"steward"}
        assert (await service.enforce(restored, "admin.inspect", initial.tenant)).effect == "permit"
        async with transaction(store, restored, False) as unit:
            records = await (await unit.repository(PolicyAuditRecord)).list()
            recoveries = [a for a in records if a.action == "admin.recover"]
            assert sorted(a.outcome for a in recoveries) == ["deny", "permit"]
            (audit,) = [a for a in recoveries if a.outcome == "permit"]
            assert result["key"] not in audit.model_dump_json()
            assert await (await unit.audit()).verify() >= 4
    finally:
        await engine.dispose()
