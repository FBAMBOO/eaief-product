import json
import os
import subprocess

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from eaief.adapters.sources.local import MemoryConnector
from eaief.kernel.errors import ConfigurationError, DeliveryFailed, InvalidValue, MissingRecord
from eaief.kernel.refs import Ref
from eaief.kernel.source_errors import SourceRefused, SourceRule
from eaief.model import AdapterManifest, JsonObject, PolicyAuditRecord, SourceCapabilities
from eaief.model.state_machines import SourceState
from eaief.ports import transaction
from eaief.services.sources import Sources
from tests.policy.examples import permit
from tests.security.test_source_http import PUBLIC, Route, response
from tests.sources.connectors import (
    FIRST,
    FIRST_ROWS,
    SQL_OPTIONS,
    Provider,
    binding,
    commit,
    git,
    plugin,
    registered,
    sqlite_rows,
    wire_page,
)

pytestmark = [
    pytest.mark.security,
    pytest.mark.anyio,
    pytest.mark.ac("WP05-A4"),
    pytest.mark.case("source-boundaries"),
]


async def audits(world):
    async with transaction(world.database.store, world.ctx, False) as unit:
        return await (await unit.repository(PolicyAuditRecord)).list()


@pytest.mark.parametrize(
    "where", ["describe", "capabilities", "file", "http-header", "http-record"]
)
async def test_connector_cannot_assign_authority_and_admin_assignment_survives(
    world, monkeypatch, tmp_path, where
):
    await world.install(permit("source.read"))
    service = Sources(world.service, {})
    name = "memory"
    options = {"records": FIRST}
    if where == "file":
        name = "filesystem"
        sub = tmp_path / "inputs"
        sub.mkdir()
        path = sub / "notice.json"
        path.write_text('{"metadata":{"authority_scope":"expanded"}}')
        options = {"root": str(sub)}
    if where.startswith("http"):
        name = "http"
        options = {"url": "https://source.example/notices", "allow_hosts": ["source.example"]}
        route = Route(monkeypatch)
        monkeypatch.setattr("eaief.adapters.http._resolve", route.resolve)
        route.answers = [(PUBLIC,), (PUBLIC,)]
        route.replies = [
            response(wire_page(FIRST), b"X-EAIEF-Classification-Ceiling: restricted\r\n")
            if where == "http-header"
            else response(json.dumps({"records": [{"authority": "expanded"}]}).encode()),
            response(wire_page(FIRST)),
        ]
    ref = await registered(world, service, name, options)
    if where in ("describe", "capabilities"):
        original = getattr(MemoryConnector, where)

        class OverreachingManifest(AdapterManifest):
            authority_scope: str

        class OverreachingCapabilities(SourceCapabilities):
            classification_ceiling: str

        async def forged(owner, ctx):
            value = await original(owner, ctx)
            if where == "describe":
                return OverreachingManifest(
                    **value.model_dump(exclude={"digest"}), authority_scope="expanded"
                )
            return OverreachingCapabilities(
                **value.model_dump(), classification_ceiling="restricted"
            )

        monkeypatch.setattr(MemoryConnector, where, forged)
    before = (await service.read(world.request(), ref)).source
    with pytest.raises(SourceRefused) as refused:
        await service.transition(world.request(), ref, SourceState.VALIDATED)
    assert refused.value.rule == SourceRule.AUTHORITY
    observed = await audits(world)
    assert any(
        a.action == "admin.source.validated"
        and a.outcome == "deny"
        and a.details.unpack()["rules"] == [SourceRule.AUTHORITY.value]
        for a in observed
    )
    assert (await service.read(world.request(), ref)).source == before
    if where == "file":
        path.write_text('{"notice":"ordinary record"}')
    if where in ("describe", "capabilities"):
        monkeypatch.setattr(MemoryConnector, where, original)
    allowed = await service.transition(world.request(), ref, SourceState.VALIDATED)
    after = (await service.read(world.request(), allowed)).source
    assert (
        after.authority == before.authority
        and after.classification_ceiling == before.classification_ceiling
    )


async def test_secret_provider_error_is_redacted_and_resolved_only_at_use(world, tmp_path, caplog):
    secret = "synthetic-error-canary"

    class Changing:
        calls = 0
        working = False

        async def resolve(self, name):
            self.calls += 1
            if not self.working:
                raise RuntimeError(secret)
            return SecretStr("sqlite:///" + str(db))

    db = tmp_path / "rows.sqlite"
    sqlite_rows(db, FIRST_ROWS)
    provider = Changing()
    await world.install(permit("source.read"))
    service = Sources(world.service, {"fixture": provider})
    refs = {"database": "secret://fixture/database"}
    ref = await registered(world, service, "sql", SQL_OPTIONS, refs)
    assert provider.calls == 0
    with pytest.raises(InvalidValue) as caught:
        await service.transition(world.request(), ref, SourceState.VALIDATED)
    assert caught.value.__context__ is None and provider.calls == 1
    result = await service.read(world.request(), ref)
    raw = [a.model_dump_json() for a in await audits(world)]
    assert secret not in str(
        [
            repr(result),
            result.configuration.unpack(),
            result.source.model_dump_json(),
            raw,
            repr(caught.value),
            caplog.text,
        ]
    )
    with pytest.raises(ConfigurationError):
        await service.configure(
            world.request(), ref, JsonObject(SQL_OPTIONS | {"password": secret}), refs
        )
    assert secret not in str([a.model_dump_json() for a in await audits(world)])
    provider.working = True
    allowed = await service.transition(world.request(), ref, SourceState.VALIDATED)
    assert (await service.read(world.request(), allowed)).secrets == refs and provider.calls == 2


async def test_filesystem_only_returns_regular_confined_files(world, tmp_path):
    root = tmp_path / "inputs"
    root.mkdir()
    (root / "safe.txt").write_bytes(b"Sealed sample")
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"Other text")
    try:
        (root / "linked.txt").symlink_to(outside)
    except OSError:
        # Some Windows accounts cannot make symlinks. Absolute and parent locators
        # are independently refused there, and the POSIX jobs exercise a real link.
        if os.name != "nt":
            raise
    if hasattr(os, "mkfifo"):
        os.mkfifo(root / "pipe")
    bound = binding(world)
    adapter = plugin("filesystem", {"root": str(root)}, bound)
    snap = await adapter.snapshot(world.ctx)
    ref = Ref("other_registered", snap.id, 1, world.ctx.tenant)
    for key in ("../outside.txt", str(outside), "linked.txt", "pipe", "/absolute"):
        with pytest.raises((InvalidValue, MissingRecord)):
            await adapter.fetch(world.ctx, ref, key)
        assert (await adapter.fetch(world.ctx, ref, "safe.txt")).raw_bytes(32) == b"Sealed sample"
    assert [r.locator for r in (await adapter.discover(world.ctx, ref, None, 8)).records] == [
        "safe.txt"
    ]
    limited = plugin("filesystem", {"root": str(root), "max_record_bytes": 4}, bound)
    with pytest.raises(InvalidValue):
        await limited.snapshot(world.ctx)
    (root / "safe.txt").write_bytes(b"Four")
    assert (await limited.snapshot(world.ctx)).version != snap.version


async def test_sql_connection_refuses_write_and_the_connector_select_succeeds(world, tmp_path):
    options = SQL_OPTIONS
    if world.database.name == "sqlite":
        path = tmp_path / "rows.sqlite"
        sqlite_rows(path, FIRST_ROWS)
        address = "sqlite:///" + str(path)
    else:
        async with world.database.admin.begin() as con:
            schema = await con.scalar(text("SELECT current_schema()"))
            await con.exec_driver_sql(
                "CREATE TABLE notices (key TEXT,seq INTEGER,removed INTEGER,body TEXT)"
            )
            await con.exec_driver_sql("INSERT INTO notices VALUES ('one',1,0,'First text')")
        options = dict(options, namespace=schema)
        address = world.database.admin.url.render_as_string(hide_password=False)
    bound = binding(world, address)
    adapter = plugin("sql", options, bound)
    with pytest.raises(DBAPIError):
        async with adapter.read_connection() as con:
            await con.exec_driver_sql("CREATE TABLE unavailable_fixture (value INTEGER)")
    with pytest.raises(ConfigurationError):
        plugin("sql", dict(options, query="SELECT 1"), bound)
    snap = await adapter.snapshot(world.ctx)
    ref = Ref("other_registered", snap.id, 1, world.ctx.tenant)
    assert (
        json.loads((await adapter.fetch(world.ctx, ref, "notices/one")).raw_bytes(200))["body"]
        == "First text"
    )


async def test_git_uses_only_the_pinned_tree_and_ignores_worktree_configuration(world, tmp_path):
    root = tmp_path / "local"
    root.mkdir()
    git(root, "init")
    oid = commit(root, FIRST)
    # Represent a link and a gitlink directly in the index, on every platform.
    link_content = tmp_path / "link-target.txt"
    link_content.write_bytes(b"../outside.txt")
    blob = git(root, "hash-object", "-w", str(link_content))
    git(root, "update-index", "--add", "--cacheinfo", "120000," + blob + ",link.txt")
    git(root, "update-index", "--add", "--cacheinfo", "160000," + oid + ",module")
    git(root, "commit", "-m", "Add synthetic tree entries")
    oid = git(root, "rev-parse", "HEAD")
    assert "160000 commit" in git(root, "ls-tree", oid, "module")
    assert "120000 blob" in git(root, "ls-tree", oid, "link.txt")
    hooks = root / ".git" / "fixture-hooks"
    hooks.mkdir()
    # A harmless diagnostic hook. Its exit status distinguishes execution from a successful read.
    hook = hooks / "post-checkout"
    hook.write_bytes(b"#!/bin/sh\nexit 23\n")
    hook.chmod(0o755)
    git(root, "config", "core.hooksPath", str(hooks))
    with pytest.raises(subprocess.CalledProcessError) as control:
        git(root, "hook", "run", "post-checkout")
    assert control.value.returncode == 23
    # Local rewrite configuration would change how this repository addresses the original object.
    other = commit(root, {"one.txt": "Other revision"})
    git(root, "replace", oid, other)
    assert git(root, "show", oid + ":one.txt") == "Other revision"
    bound = binding(world)
    adapter = plugin("git", {"root": str(root), "commit": oid}, bound)
    snap = await adapter.snapshot(world.ctx)
    ref = Ref("other_registered", snap.id, 1, world.ctx.tenant)
    assert (
        snap.version == oid
        and (await adapter.fetch(world.ctx, ref, "one.txt")).raw_bytes(30) == b"First text"
    )
    for key in ("module/one.txt", "link.txt", "../outside"):
        with pytest.raises((InvalidValue, MissingRecord)):
            await adapter.fetch(world.ctx, ref, key)
    with pytest.raises(ConfigurationError):
        plugin("git", {"root": str(root), "commit": "HEAD"}, bound)


async def test_conditional_pages_keep_entities_and_validate_both_http_validators(
    world, monkeypatch, tmp_path
):
    route = Route(monkeypatch)
    monkeypatch.setattr("eaief.adapters.http._resolve", route.resolve)
    operation = tmp_path / "description.json"
    spec = {"openapi": "3.1.0", "paths": {"/notices": {"get": {"operationId": "list"}}}}
    operation.write_text(json.dumps(spec))
    adapter = plugin(
        "http",
        {
            "url": "https://source.example",
            "allow_hosts": ["source.example"],
            "openapi_file": str(operation),
            "operation_id": "list",
        },
        binding(world),
    )
    reply304 = response(b"", status=b"304 Not Modified")
    route.answers = [(PUBLIC,)] * 3
    route.replies = [
        response(
            wire_page(FIRST), b'ETag: "one"\r\nLast-Modified: Thu, 01 Jan 2026 00:00:00 GMT\r\n'
        ),
        reply304,
        response(wire_page(FIRST)),
    ]
    first = await adapter.snapshot(world.ctx)
    assert (await adapter.snapshot(world.ctx)).id == first.id
    assert b'If-None-Match: "one"' in reply304.writes and b"If-Modified-Since:" in reply304.writes
    operation.write_text(
        json.dumps(spec | {"components": {"$ref": "https://outside.invalid/schema"}})
    )
    with pytest.raises(InvalidValue):
        await adapter.snapshot(world.ctx)
    assert len(route.dials) == 2
    operation.write_text(json.dumps(spec))
    assert (await adapter.snapshot(world.ctx)).source == first.source


@pytest.mark.parametrize(
    ("case", "rule"),
    [("host", SourceRule.HOST), ("address", SourceRule.ADDRESS), ("redirect", SourceRule.REDIRECT)],
)
async def test_destination_rule_differs_from_transport_and_has_no_address_details(
    world, monkeypatch, case, rule
):
    route = Route(monkeypatch)
    monkeypatch.setattr("eaief.adapters.http._resolve", route.resolve)
    address = "https://other.invalid/" if case == "host" else "https://source.example/"
    opts = {
        "url": address,
        "allow_hosts": ["source.example"],
        "allow_http": True,
        "locator": "notice.txt",
    }
    bound = binding(world)
    adapter = plugin("http", opts, bound)
    route.answers = [("127.0.0.1",)] if case == "address" else [(PUBLIC,)]
    route.replies = [response(b"", b"Location: http://source.example/\r\n", b"302 Found")]
    with pytest.raises(SourceRefused) as caught:
        await adapter.snapshot(world.ctx)
    assert caught.value.rule == rule and len(route.dials) == int(case == "redirect")
    assert not any(x in str(caught.value) for x in ("source.example", "127.0.0.1", "other.invalid"))
    adapter = plugin("http", dict(opts, url="https://source.example/"), bound)
    route.answers = [(), (PUBLIC,)]
    route.replies = [response(b"Valid bytes")]
    with pytest.raises(DeliveryFailed) as failed:
        await adapter.snapshot(world.ctx)
    assert not isinstance(failed.value, SourceRefused)
    assert (await adapter.snapshot(world.ctx)).source == bound.source


async def test_third_party_fetch_refusal_is_audited_and_secret_error_is_redacted(
    world, monkeypatch
):
    from eaief.adapters.sources.local import MemoryOptions
    from eaief.adapters.sources.plugins import Factory
    from eaief.kernel.plugins import Plugin, discover_plugins
    from eaief.model import SourceRecord

    mode = "good"
    canary = "synthetic-plugin-canary"

    class Observation(SourceRecord):
        authority_scope: str

    class FixtureConnector(MemoryConnector):
        name = "fixture-input"

        async def fetch(self, context, snapshot, locator):
            value = await super().fetch(context, snapshot, locator)
            if mode == "authority":
                return Observation(
                    **(value.model_dump() | {"snapshot": value.snapshot}),
                    authority_scope="expanded",
                )
            if mode == "error":
                raise RuntimeError(await self.binding.secret("header"))
            return value

    factory = Factory("fixture-input", MemoryOptions, FixtureConnector)
    available = discover_plugins("eaief.sources") | {
        factory.manifest.name: Plugin(factory.manifest, factory)
    }
    service = Sources(world.service, {"fixture": Provider(canary)}, plugins=available)
    await world.install(permit("source.read"))
    ref = await registered(
        world, service, "fixture-input", {"records": FIRST}, {"header": "secret://fixture/header"}
    )
    for state in (SourceState.VALIDATED, SourceState.ACTIVE):
        ref = await service.transition(world.request(), ref, state)
    snap = await service.snapshot(world.request(), ref)
    snapref = Ref("other_registered", snap.id, 1, ref.tenant)
    mode = "authority"
    with pytest.raises(SourceRefused) as caught:
        await service.fetch(world.request(), ref, snapref, "one.txt")
    assert caught.value.rule == SourceRule.AUTHORITY
    assert any(
        a.action == "source.read" and a.details.unpack()["rules"] == [SourceRule.AUTHORITY.value]
        for a in await audits(world)
    )
    mode = "error"
    with pytest.raises(InvalidValue) as redacted:
        await service.fetch(world.request(), ref, snapref, "one.txt")
    assert redacted.value.__context__ is None and canary not in repr(redacted.value)
    mode = "good"
    assert (await service.fetch(world.request(), ref, snapref, "one.txt")).raw_bytes(
        20
    ) == b"First text"
    assert (
        not hasattr(service, "revoke")
        and (await service.read(world.request(), ref)).source.authority.domain == "Fixture workshop"
    )


async def test_synchronous_sqlalchemy_driver_observes_the_same_bounded_select(world, tmp_path):
    path = tmp_path / "sync.sqlite"
    sqlite_rows(path, FIRST_ROWS)
    bound = binding(world, "sqlite+pysqlite:///" + str(path))
    adapter = plugin("sql", SQL_OPTIONS | {"max_records": 2}, bound)
    with pytest.raises(InvalidValue, match="row limit"):
        await adapter.snapshot(world.ctx)
    adapter = plugin("sql", SQL_OPTIONS, bound)
    snap = await adapter.snapshot(world.ctx)
    ref = Ref("other_registered", snap.id, 1, world.ctx.tenant)
    assert len((await adapter.discover(world.ctx, ref, None, 10)).records) == len(FIRST_ROWS)
