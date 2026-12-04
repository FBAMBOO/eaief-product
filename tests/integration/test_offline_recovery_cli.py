"""Exercise the installed offline recovery command on migrated synthetic databases."""

import json
import sys
import sysconfig
from dataclasses import replace
from pathlib import Path

import anyio
import pytest
import yaml
from click.testing import CliRunner
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import URL

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import migrate
from eaief.cli import main
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import PolicyDenied
from eaief.model import PolicyAuditRecord
from eaief.model.policy import epoch
from eaief.ports import transaction
from eaief.services.admin import Identity, generate_key
from eaief.services.policy import Enforcement, Policies, default_bundle
from tests.policy.examples import permit
from tests.storage.examples import context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP04-A5"),
    pytest.mark.case("offline-recovery-cli"),
]


async def test_operator_cli_restores_administration_and_replays_only_identifier(
    tmp_path, monkeypatch
):
    path = tmp_path / "workshop.sqlite"
    engine = database_engine(URL.create("sqlite", database=str(path)))
    try:
        await migrate(engine, "upgrade")
        monkeypatch.setenv("EAIEF_DATABASE_URL", str(path))
        await check_installed_recovery(SQLStore(engine, SystemClock()))
    finally:
        await engine.dispose()


@pytest.mark.postgres
async def test_postgres_operator_cli_reports_both_revisions(pg_database, monkeypatch):
    # asyncpg accepts per-connection settings in its DSN. Use the same isolated
    # schema and restricted application role as the in-process fixture.
    async with pg_database.store.engine.connect() as connection:
        namespace = await connection.scalar(text("SELECT current_schema()"))
    dsn = pg_database.store.engine.url.set(drivername="postgresql").update_query_dict(
        {"search_path": namespace}
    )
    url = URL.create("postgresql+asyncpg", query={"dsn": dsn.render_as_string(hide_password=False)})
    monkeypatch.setenv("EAIEF_DATABASE_URL", url.render_as_string(hide_password=False))
    await check_installed_recovery(pg_database.store)


async def check_installed_recovery(store):
    clock = SystemClock()
    service = Enforcement(store, clock, lambda: BuiltinEngine(clock))
    identity = Identity(service)
    executable = Path(sysconfig.get_path("scripts")) / (
        "eaief.exe" if sys.platform == "win32" else "eaief"
    )
    ctx = context(service.ids.new("ten"), service.ids.new("pri"))
    target = service.ids.new("pri")
    args = [
        str(executable),
        "admin",
        "recover",
        "--tenant",
        ctx.tenant,
        "--principal",
        target,
        "--name",
        "Recovery curator",
        "--request-id",
        service.ids.new("req"),
    ]

    async def prepare():
        generated = await anyio.run_process([str(executable), "admin", "prepare-key"])
        return json.loads(generated.stdout)

    candidate = await prepare()
    args[3:3] = ["--key-id", candidate["identifier"], "--verifier", candidate["verifier"]]
    unknown = await anyio.run_process(args, check=False)
    assert unknown.returncode == 1 and not unknown.stdout
    assert json.loads(unknown.stderr)["type"] == "urn:eaief:problem:record-not-found"
    initial = await identity.bootstrap(
        ctx, "Workshop", "Curator", role="steward", registration=generate_key().registration
    )
    with pytest.raises(PolicyDenied):
        await service.enforce(ctx, "admin.recover", initial.tenant)
    policies = Policies(service)
    data = default_bundle("steward").unpack()
    data["rules"].append(permit("read"))
    chosen = await policies.install(ctx, initial.tenant, yaml.safe_dump(data))
    await policies.activate(replace(ctx, request_id=service.ids.new("req")), initial.tenant, chosen)
    await identity.set_enabled(
        replace(ctx, request_id=service.ids.new("req")),
        initial.tenant,
        False,
        acknowledge_lockout=True,
    )
    issued = await anyio.run_process(args)
    # Exercise issuance via the installed executable and replay via the same
    # Click command in-process so coverage observes the operator composition.
    replay = await anyio.to_thread.run_sync(CliRunner().invoke, main, args[1:])
    assert replay.exit_code == 0 and not issued.stderr and not replay.stderr
    result, public = json.loads(issued.stdout), json.loads(replay.stdout)
    assert public == {"identifier": result["identifier"]}
    restored = await identity.authenticate(
        ctx.tenant,
        SecretStr(candidate["key"]),
        purpose=ctx.purpose,
        request_id=ctx.request_id,
        trace_id=ctx.trace_id,
        control_mode=ctx.control_mode,
    )
    assert restored.principal == target and restored.roles == {"steward"}
    assert (await service.enforce(restored, "admin.inspect", initial.tenant)).effect == "permit"
    assert set(result) == {"identifier", "revision_before", "revision_after"}
    assert result["revision_before"] == result["revision_after"] == chosen
    assert (await service.enforce(restored, "read", initial.tenant)).policy_epoch == chosen

    next_key = await prepare()
    args[4], args[6] = next_key["identifier"], next_key["verifier"]
    args[-1] = service.ids.new("req")
    packaged = epoch(default_bundle("steward"))
    selected = json.loads((await anyio.run_process([*args, "--packaged-policy"])).stdout)
    assert (selected["revision_before"], selected["revision_after"]) == (chosen, packaged)
    conflict = await anyio.run_process([*args, "--policy-revision", packaged], check=False)
    assert conflict.returncode == 1 and json.loads(conflict.stderr)["status"] == 409
    both = await anyio.run_process(
        [*args, "--policy-revision", chosen, "--packaged-policy"], check=False
    )
    assert both.returncode != 0 and not both.stdout
    next_key = await prepare()
    args[4], args[6] = next_key["identifier"], next_key["verifier"]
    args[-1] = service.ids.new("req")
    stored = json.loads((await anyio.run_process([*args, "--policy-revision", chosen])).stdout)
    assert (stored["revision_before"], stored["revision_after"]) == (packaged, chosen)
    help_text = (
        await anyio.run_process([str(executable), "admin", "recover", "--help"])
    ).stdout.decode("utf-8")
    assert "--packaged-policy" in help_text and "active" in help_text.lower()
    async with transaction(store, restored, False) as unit:
        records = await (await unit.repository(PolicyAuditRecord)).list()
        recoveries = [a for a in records if a.action == "admin.recover"]
        assert sorted(a.outcome for a in recoveries) == ["deny", "permit", "permit", "permit"]
        transitions = {
            (a.details.unpack()["revision_before"], a.details.unpack()["revision_after"])
            for a in recoveries
            if a.outcome == "permit"
        }
        assert transitions == {(chosen, chosen), (chosen, packaged), (packaged, chosen)}
        assert all(candidate["key"] not in a.model_dump_json() for a in recoveries)
        assert await (await unit.audit()).verify() >= 6
