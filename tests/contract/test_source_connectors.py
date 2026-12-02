from dataclasses import replace

import pytest
from sqlalchemy import text

from eaief.kernel.errors import InvalidValue
from eaief.kernel.plugins import discover_plugins
from eaief.model import SourceRecord
from eaief.ports.testing import SourceExample, source_connector_kit
from tests.security.test_source_http import Route, response
from tests.sources.connectors import (
    FIRST,
    FIRST_ROWS,
    SECOND,
    SECOND_ROWS,
    SQL_OPTIONS,
    Provider,
    binding,
    commit,
    git,
    plugin,
    sql_oracle,
    sqlite_rows,
    wire_page,
    write_files,
)

pytestmark = [
    pytest.mark.contract,
    pytest.mark.anyio,
    pytest.mark.ac("WP05-A1"),
    pytest.mark.case("connector-port"),
]


async def test_installed_plugins_cover_the_declared_sources():
    assert set(discover_plugins("eaief.sources")) >= {"filesystem", "git", "http", "memory", "sql"}


@pytest.mark.parametrize("name", ["memory", "filesystem", "git", "http", "sql"])
async def test_source_kit_reads_pinned_views_changes_and_resumable_deletions(
    name, world, tmp_path, monkeypatch
):
    bound = binding(world)
    root = tmp_path / "source"
    root.mkdir()
    first = {k: v.encode() for k, v in FIRST.items()}
    second = {k: v.encode() for k, v in SECOND.items()}
    if name == "memory":
        options = {"records": FIRST}
    elif name == "filesystem":
        write_files(root, FIRST)
        options = {"root": str(root)}
    elif name == "git":
        git(root, "init")
        options = {"root": str(root), "commit": commit(root, FIRST)}
    elif name == "http":
        route = Route(monkeypatch)
        monkeypatch.setattr("eaief.adapters.http._resolve", route.resolve)
        route.answers *= 12
        for _ in range(3):
            route.replies.extend(
                [
                    response(wire_page({"one.txt": FIRST["one.txt"]}, 2)),
                    response(wire_page({k: v for k, v in FIRST.items() if k != "one.txt"})),
                ]
            )
        options = {"url": "https://source.example/notices", "allow_hosts": ["source.example"]}
    elif world.database.name == "postgres":
        namespace = world.database.admin.sync_engine.url
        async with world.database.admin.begin() as con:
            schema = await con.scalar(text("SELECT current_schema()"))
            await con.exec_driver_sql(
                "CREATE TABLE notices (key TEXT PRIMARY KEY,seq INTEGER,removed INTEGER,body TEXT)"
            )
            await con.execute(
                text("INSERT INTO notices VALUES (:k,:s,:d,:v)"),
                [dict(k=k, s=s, d=d, v=v) for k, s, d, v in FIRST_ROWS],
            )
        bound = replace(
            bound,
            references={"database": "secret://fixture/connection"},
            providers={"fixture": Provider(namespace.render_as_string(hide_password=False))},
        )
        options = dict(SQL_OPTIONS, namespace=schema)
        first, second = sql_oracle(FIRST_ROWS), sql_oracle(SECOND_ROWS)
    else:
        db = root / "source.sqlite"
        sqlite_rows(db, FIRST_ROWS)
        bound = replace(
            bound,
            references={"database": "secret://fixture/connection"},
            providers={"fixture": Provider("sqlite:///" + str(db))},
        )
        options = SQL_OPTIONS
        first, second = sql_oracle(FIRST_ROWS), sql_oracle(SECOND_ROWS)
    adapter = plugin(name, options, bound)

    async def advance():
        if name == "memory":
            return plugin(name, {"records": SECOND}, bound)
        if name == "filesystem":
            write_files(root, SECOND)
        if name == "git":
            return plugin(name, dict(options, commit=commit(root, SECOND)), bound)
        if name == "http":
            route.replies.append(response(wire_page(SECOND)))
        if name == "sql":
            if world.database.name == "postgres":
                async with world.database.admin.begin() as con:
                    await con.execute(
                        text(
                            "INSERT INTO notices VALUES (:k,:s,:d,:v) ON CONFLICT (key) DO UPDATE SET seq=excluded.seq,removed=excluded.removed,body=excluded.body"
                        ),
                        [dict(k=k, s=s, d=d, v=v) for k, s, d, v in SECOND_ROWS],
                    )
            else:
                sqlite_rows(db, SECOND_ROWS)
        return adapter

    await source_connector_kit.check_behaviour(
        adapter, world.ctx, SourceExample(bound.source, first, second, advance)
    )


async def test_wrong_connector_fails_the_same_kit(world):
    bound = binding(world)
    adapter = plugin("memory", {"records": FIRST}, bound)
    fetch = adapter.fetch

    async def wrong(context, snapshot, locator):
        original = await fetch(context, snapshot, locator)
        return SourceRecord.from_bytes(
            locator=locator,
            snapshot=original.snapshot,
            media_type=original.media_type,
            raw=b"wrong",
            acl=(),
        )

    async def advance():
        return plugin("memory", {"records": SECOND}, bound)

    sample = SourceExample(
        bound.source,
        {k: v.encode() for k, v in FIRST.items()},
        {k: v.encode() for k, v in SECOND.items()},
        advance,
    )
    adapter.fetch = wrong
    with pytest.raises(InvalidValue, match="disagree"):
        await source_connector_kit.check_behaviour(adapter, world.ctx, sample)
    adapter.fetch = fetch
    await source_connector_kit.check_behaviour(adapter, world.ctx, sample)


async def test_legacy_tombstone_keeps_its_original_wire_and_digest(world):
    from eaief.kernel.canonical import canonical_json, digest
    from eaief.model import Tombstone

    now = world.database.clock.now()
    ref = world.target("source", "src")
    old = Tombstone(
        id=world.service.ids.new("tmb"),
        tenant=ref.tenant,
        revision=1,
        created_at=now,
        created_by=world.ctx.principal,
        source=ref,
        locator="removed.txt",
        deleted_at=now,
    )
    content = old.model_dump(
        mode="json",
        exclude={"position", "digest", "id", "tenant", "created_by", "created_at", "revision"},
    )
    assert old.digest == digest(content)
    wire = canonical_json(old.model_dump(mode="json"))
    assert b'"position"' not in wire
    reread = Tombstone.model_validate_json(wire)
    assert reread.position is None and reread.digest == old.digest and reread == old
    fields = old.model_dump(mode="json", exclude={"digest"})
    positioned = Tombstone.model_validate_json(canonical_json(fields | {"position": "page one"}))
    assert positioned.digest == digest(content | {"position": "page one"}) != old.digest
    for invalid in (
        fields | {"digest": positioned.digest},
        fields | {"position": "page one", "digest": old.digest},
    ):
        with pytest.raises(InvalidValue, match="digest"):
            Tombstone.model_validate_json(canonical_json(invalid))
