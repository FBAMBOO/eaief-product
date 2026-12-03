"""Verify which side of the connector port supplied each value, with valid neighbours."""

import json
import os
import sqlite3
from contextlib import closing

import pytest
from sqlalchemy import text

from eaief.adapters.sources.local import MemoryConnector
from eaief.kernel.errors import DeliveryFailed, InvalidValue
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.source_errors import SourceRefused, SourceRule
from eaief.model import SourcePage, SourceRecord
from eaief.services.sources import Ingestion, Sources
from tests.integration.test_source_manifest import activate, address, ref, stored
from tests.policy.examples import permit
from tests.security.test_source_boundaries import audits
from tests.security.test_source_http import PUBLIC, Route, response
from tests.sources.connectors import SQL_OPTIONS, Provider, binding, commit, git, plugin

pytestmark = [
    pytest.mark.security,
    pytest.mark.anyio,
    pytest.mark.ac("WP05-A4"),
    pytest.mark.case("record-refusal-isolation"),
]

DOCUMENTS = {
    "a.json": (
        "application/json",
        '{"authority":"Sample panel","metadata":{"classification_ceiling":"internal"}}',
    ),
    "b.csv": ("text/csv", "authority,classification_ceiling\nSample panel,internal\n"),
    "c.html": ("text/html", "<p>authority and classification_ceiling describe this notice.</p>"),
    "middle.txt": ("text/plain", "X" * 200),
    "z.txt": ("text/plain", "Neighbouring notice"),
}


async def sql_documents(world, tmp_path, rows):
    options = SQL_OPTIONS | {
        "columns": ["key", "seq", "removed", "body", "media", "authority"],
        "content_column": "body",
        "media_type_column": "media",
    }
    values = [
        dict(k=k, seq=i, media=m, body=b, authority="Sample panel")
        for i, (k, (m, b)) in enumerate(rows.items())
    ]
    create = "CREATE TABLE notices (key TEXT PRIMARY KEY, seq INTEGER, removed INTEGER, body TEXT, media TEXT, authority TEXT)"
    write = "INSERT INTO notices VALUES (:k,:seq,0,:body,:media,:authority)"
    if world.database.name == "postgres":
        async with world.database.admin.begin() as conn:
            options["namespace"] = await conn.scalar(text("SELECT current_schema()"))
            await conn.exec_driver_sql(create)
            await conn.execute(text(write), values)
        url = world.database.admin.url.render_as_string(hide_password=False)
    else:
        path = tmp_path / "notices.sqlite"
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(create)
            conn.executemany(write, values)
        url = "sqlite:///" + str(path)
    return options, url


@pytest.mark.parametrize("name", ["filesystem", "http", "sql", "git", "memory"])
async def test_document_fields_parse_and_a_refused_neighbour_keeps_its_locator(
    world, tmp_path, monkeypatch, name
):
    await world.install(permit("source.read"), permit("source.ingest", id="ingest"))
    values = {k: v for k, (_, v) in DOCUMENTS.items()}
    providers = {}
    refs = {}
    if name == "sql":
        options, url = await sql_documents(world, tmp_path, DOCUMENTS)
        providers = {"fixture": Provider(url)}
        refs = {"database": "secret://fixture/reader"}
    elif name == "http":
        route = Route(monkeypatch)
        monkeypatch.setattr("eaief.adapters.http._resolve", route.resolve)
        route.answers = [(PUBLIC,)] * 4
        page = json.dumps(
            {
                "metadata": {"classification_ceiling": "restricted"},
                "authority": "Sample panel",
                "records": [
                    {"locator": k, "media_type": m, "content": b, "authority_scope": "expanded"}
                    for k, (m, b) in DOCUMENTS.items()
                ],
            }
        ).encode()
        route.replies = [
            response(page, b"X-EAIEF-Classification-Ceiling: restricted\r\n") for _ in range(4)
        ]
        options = {"url": "https://sample.invalid/notices", "allow_hosts": ["sample.invalid"]}
    elif name == "memory":
        options = {"records": values}
    else:
        root = tmp_path / "documents"
        root.mkdir()
        if name == "git":
            git(root, "init")
            options = {"root": str(root), "commit": commit(root, values)}
        else:
            for key, raw in values.items():
                (root / key).write_bytes(raw.encode("utf-8"))
            options = {"root": str(root)}
    service = Sources(world.service, providers)
    target = await activate(world, service, name, options | {"max_record_bytes": 100}, refs)
    standing = (await service.read(world.request(), target)).source
    snap = await service.snapshot(world.request(), target)
    page = await service.discover(world.request(), target, ref(snap), None, 10)
    assert len(page.records) == len(DOCUMENTS)
    prefix = "notices/" if name == "sql" else ""
    by_key = {r.locator.removeprefix(prefix): r for r in page.records}
    assert set(by_key) == set(DOCUMENTS)
    intake = Ingestion(service)
    run = await intake.run(world.request(), target)
    parsers = discover_plugins("eaief.parsers")
    for key, parser in (
        ("a.json", "json"),
        ("b.csv", "csv"),
        ("c.html", "html"),
        ("z.txt", "text"),
    ):
        record = by_key[key]
        assert record.refusal is None and record.raw_bytes(100) == values[key].encode()
        assert await service.fetch(world.request(), target, ref(snap), prefix + key) == record
        segments = await parsers[parser].factory({}).parse(world.ctx, record)
        assert all(s.trust == "untrusted" for s in segments)
        expected = {
            "json": ["Sample panel", "internal"],
            "csv": ["authority", "classification_ceiling", "Sample panel", "internal"],
            "html": ["authority and classification_ceiling describe this notice."],
            "text": ["Neighbouring notice"],
        }
        assert [s.text for s in segments] == expected[parser]
        obj = await intake.read(world.request(), target, prefix + key)
        assert obj.provenance.content_digest == address(values[key].encode())
        assert obj.payload.content.unpack()["segments"] == [
            s.model_dump(mode="json") for s in segments
        ]
    refused = by_key["middle.txt"]
    assert refused.refusal.reason == "oversized" and refused.refusal.observed_size == 200
    expected_digest = (
        None if name in ("filesystem", "git") else address(values["middle.txt"].encode())
    )
    assert refused.refusal.content_digest == expected_digest
    item = await intake.quarantine(world.request(), target, run.snapshot, prefix + "middle.txt")
    assert (item.reason, item.observed_size, item.content_digest) == (
        "oversized",
        200,
        expected_digest,
    )
    with pytest.raises(InvalidValue, match="oversized"):
        refused.raw_bytes(1000)
    assert {r["document"] for r in await stored(world, "source_blobs")} == {
        value.encode() for key, value in values.items() if key != "middle.txt"
    }
    assert (await service.read(world.request(), target)).source == standing
    assert all(
        SourceRule.AUTHORITY.value not in a.details.unpack().get("rules", [])
        for a in await audits(world)
    )


async def test_sql_row_with_authority_columns_is_an_ordinary_json_document(world, tmp_path):
    options, url = await sql_documents(world, tmp_path, {"plain": ("text/plain", "Ordinary note")})
    del options["content_column"], options["media_type_column"]
    bound = binding(world, url)
    adapter = plugin("sql", options, bound)
    snap = await adapter.snapshot(world.ctx)
    record = await adapter.fetch(world.ctx, ref(snap), "notices/plain")
    assert (
        json.loads(record.raw_bytes(250))["authority"] == "Sample panel" and record.refusal is None
    )


async def test_individual_plugin_assertion_is_audited_and_neighbours_delivered(world, monkeypatch):
    await world.install(permit("source.read"))
    service = Sources(world.service, {})
    target = await activate(
        world,
        service,
        "memory",
        {"records": {"a.txt": "First", "b.txt": "Middle", "c.txt": "Last"}},
    )
    snap = await service.snapshot(world.request(), target)
    before = (await service.read(world.request(), target)).source
    original = MemoryConnector.discover

    class Declared(SourceRecord):
        authority_scope: str

    async def mixed(self, ctx, snapshot, cursor, limit):
        page = await original(self, ctx, snapshot, cursor, limit)
        first, middle, last = page.records
        forged = Declared(
            **(middle.model_dump() | {"snapshot": snapshot}), authority_scope="expanded"
        )
        return SourcePage(records=(first, forged, last))

    with monkeypatch.context() as patch:
        patch.setattr(MemoryConnector, "discover", mixed)
        batch = await service.discover(world.request(), target, ref(snap), None, 3)
    first, middle, last = batch.records
    assert [first.raw_bytes(20), last.raw_bytes(20)] == [b"First", b"Last"]
    assert middle.locator == "b.txt" and middle.refusal.reason == "authority_assignment"
    assert [
        a.details.unpack().get("rules") for a in await audits(world) if a.outcome == "deny"
    ].count([SourceRule.AUTHORITY.value]) == 1
    assert (await service.read(world.request(), target)).source == before
    assert (await service.fetch(world.request(), target, ref(snap), "b.txt")).raw_bytes(
        20
    ) == b"Middle"


async def test_unreadable_changing_and_undecodable_files_preserve_supported_records(
    world, tmp_path, monkeypatch
):
    root = tmp_path / "documents"
    root.mkdir()
    for name in ("unreadable", "changing", "ordinary"):
        (root / (name + ".txt")).write_bytes(b"Notice")
    (root / "undecodable.txt").write_bytes(bytes([255]))
    adapter = plugin("filesystem", {"root": str(root)}, binding(world))
    original_open = os.open

    def change(path, flags, *args, **kwargs):
        if path == root / "unreadable.txt":
            raise PermissionError()
        if path == root / "changing.txt":
            path.write_bytes(b"Changed notice")
        return original_open(path, flags, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", change)
        snap = await adapter.snapshot(world.ctx)
    page = await adapter.discover(world.ctx, ref(snap), None, 10)
    items = {r.locator: r for r in page.records}
    assert items["ordinary.txt"].raw_bytes(20) == b"Notice"
    for name, reason, size, sha in (
        ("unreadable", "unreadable", 6, None),
        ("changing", "changed", 14, None),
        ("undecodable", "undecodable", 1, address(bytes([255]))),
    ):
        item = items[name + ".txt"].refusal
        assert (item.reason, item.observed_size, item.content_digest) == (reason, size, sha)
    (root / "undecodable.txt").write_bytes(b"Restored")
    control = await adapter.discover(world.ctx, ref(await adapter.snapshot(world.ctx)), None, 10)
    assert all(item.refusal is None for item in control.records)


@pytest.mark.parametrize("name", ["filesystem", "sql", "git", "http", "memory"])
async def test_source_failure_or_named_budget_keeps_previous_snapshot(
    world, tmp_path, monkeypatch, name
):
    bound = binding(world)
    route = None
    if name == "filesystem":
        root = tmp_path / "root"
        root.mkdir()
        (root / "note.txt").write_bytes(b"First")
        good = plugin(name, {"root": str(root)}, bound)
        bad = plugin(name, {"root": str(root / "missing")}, bound)
    elif name == "git":
        root = tmp_path / "repository"
        root.mkdir()
        git(root, "init")
        good = plugin(
            name, {"root": str(root), "commit": commit(root, {"note.txt": "First"})}, bound
        )
        bad = plugin(name, {"root": str(root), "commit": "0" * 40}, bound)
    elif name == "sql":
        options, url = await sql_documents(world, tmp_path, {"note": ("text/plain", "First")})
        bound = binding(world, url)
        good = plugin(name, options, bound)
        bad = plugin(name, options | {"relation": "missing_relation"}, bound)
    elif name == "http":
        route = Route(monkeypatch)
        monkeypatch.setattr("eaief.adapters.http._resolve", route.resolve)
        route.answers = [(PUBLIC,), (PUBLIC,), (), (PUBLIC,)]
        route.replies = [
            response(b"First"),
            response(b"", status=b"401 Unauthorized"),
            response(b"First"),
        ]
        options = {
            "url": "https://source.invalid/notice",
            "allow_hosts": ["source.invalid"],
            "locator": "note.txt",
        }
        good = bad = plugin(name, options, bound)
    else:
        good = plugin(name, {"records": {"note.txt": "First"}}, bound)
        bad = plugin(
            name,
            {"records": {"note.txt": "First", "second.txt": "Second"}, "max_records": 1},
            bound,
        )
    first = await good.snapshot(world.ctx)
    with pytest.raises((DeliveryFailed, InvalidValue)) as caught:
        await bad.snapshot(world.ctx)
    if name == "sql":
        from dataclasses import replace

        inaccessible = (
            world.database.admin.url.set(username="fixture_missing_reader").render_as_string(
                hide_password=False
            )
            if world.database.name == "postgres"
            else "sqlite:///" + str(tmp_path / "absent.sqlite")
        )
        bad_connection = plugin(
            name, options, replace(bound, providers={"fixture": Provider(inaccessible)})
        )
        with pytest.raises(DeliveryFailed):
            await bad_connection.snapshot(world.ctx)
    if name == "memory":
        assert caught.value.rule == SourceRule.MAX_RECORDS
    if name == "http":
        with pytest.raises(DeliveryFailed):
            await bad.snapshot(world.ctx)
        with pytest.raises(SourceRefused) as refused:
            await plugin(name, options | {"allow_hosts": []}, bound).snapshot(world.ctx)
        assert refused.value.rule == SourceRule.HOST
    assert (await bound.archive.load(world.ctx, bound.source, "latest")).unpack()["snapshot"][
        "id"
    ] == first.id
    assert (await good.snapshot(world.ctx)).id == first.id


async def test_late_http_failure_publishes_no_partial_view_and_names_page_and_byte_budgets(
    world, monkeypatch
):
    route = Route(monkeypatch)
    monkeypatch.setattr("eaief.adapters.http._resolve", route.resolve)
    bound = binding(world)
    opts = {"url": "https://sample.invalid/notes", "allow_hosts": ["sample.invalid"]}
    records = [
        {"locator": "ok.txt", "media_type": "text/plain", "content": "First"},
        {
            "locator": "bad.txt",
            "media_type": "text/plain",
            "content_encoding": "base64",
            "content": "??",
        },
    ]
    first = json.dumps({"records": records}).encode()
    next_page = json.dumps({"records": records, "next": 2}).encode()
    route.answers = [(PUBLIC,)] * 8
    route.replies = [
        response(first),
        response(next_page),
        response(b"", status=b"403 Forbidden"),
        response(next_page),
        response(first),
        response(first),
    ]
    working = plugin("http", opts, bound)
    snap = await working.snapshot(world.ctx)
    assert (await working.fetch(world.ctx, ref(snap), "ok.txt")).raw_bytes(30) == b"First"
    assert (await working.fetch(world.ctx, ref(snap), "bad.txt")).refusal.reason == "undecodable"
    with pytest.raises(DeliveryFailed):
        await working.snapshot(world.ctx)
    for budget, expected in (
        ({"max_pages": 1}, SourceRule.MAX_PAGES),
        ({"max_snapshot_bytes": 20}, SourceRule.MAX_SNAPSHOT_BYTES),
    ):
        with pytest.raises(SourceRefused) as failure:
            await plugin("http", opts | budget, bound).snapshot(world.ctx)
        assert failure.value.rule == expected
    assert len(bound.archive.entries) == 1 and (await working.snapshot(world.ctx)).id == snap.id


async def test_named_snapshot_byte_budget_rolls_back_and_invalid_entries_are_local(world):
    bound = binding(world)
    valid = plugin(
        "memory",
        {"records": {"first.txt": "First", "last.txt": "Last"}, "max_snapshot_bytes": 9},
        bound,
    )
    first = await valid.snapshot(world.ctx)
    limited = plugin(
        "memory",
        {"records": {"first.txt": "First", "last.txt": "Last"}, "max_snapshot_bytes": 8},
        bound,
    )
    with pytest.raises(SourceRefused) as exceeded:
        await limited.snapshot(world.ctx)
    assert exceeded.value.rule == SourceRule.MAX_SNAPSHOT_BYTES
    assert (await valid.snapshot(world.ctx)).id == first.id
    # Invalid keys consume a record budget but never become a usable object locator.
    mixed = plugin(
        "memory", {"records": {"../invalid": "Outside", " ": "Blank", "valid.txt": "Notice"}}, bound
    )
    page = await mixed.discover(world.ctx, ref(await mixed.snapshot(world.ctx)), None, 5)
    assert [r.raw_bytes(20) for r in page.records if r.refusal is None] == [b"Notice"]
    assert [r.refusal.reason for r in page.records if r.refusal] == [
        "invalid_locator",
        "invalid_locator",
    ]
