"""Bound the governed query over one indexed 5,000-record subject history on either store."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter

import pytest
from sqlalchemy import event, func, insert, select

from eaief.adapters.parsers.core import DocumentParser, json_depth
from eaief.adapters.parsers.plugins import json as json_factory
from eaief.adapters.storage.records import wire
from eaief.adapters.storage.schema import catalogue_indexes, revisions
from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import ControllableClock
from eaief.kernel.ids import IdGenerator
from eaief.kernel.plugins import Plugin
from eaief.model import Evidence, InformationObject
from eaief.ports import transaction
from eaief.ports.catalogue_storage import claim_key, micros
from eaief.ports.source_manifest import byte_address
from eaief.services.catalog import Binding
from eaief.services.catalog.derivation import binding_key
from eaief.services.sources import Ingestion
from tests.catalog.examples import Workshop, finding, local_source

pytestmark = [pytest.mark.perf, pytest.mark.anyio]


ARCHIVED_COUNT = 4_999
PER_FILE = 500
ENVELOPE = {"id", "revision", "tenant", "created_by", "created_at", "digest"}


def archived_input(base, number):
    start = base + timedelta(days=number)
    return finding(value=number) | {
        "start": start.isoformat(),
        "end": (start + timedelta(days=1)).isoformat(),
    }


def sample_json(values):
    # The synthetic wire uses ASCII keys, strings, integers and null.
    return json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def archived_wire(template, ref, locator, row, identifier, known):
    validity = {
        "valid_from": row["start"].replace("+00:00", "Z"),
        "valid_until": row["end"].replace("+00:00", "Z"),
        "recorded_at": known.isoformat().replace("+00:00", "Z"),
        "superseded_at": None,
    }
    fields = template | {
        "id": identifier,
        "object_ref": ref,
        "locator": locator,
        "validity": validity,
        "conclusion": str(row["conclusion"]),
    }
    content_digest = byte_address(
        sample_json({k: v for k, v in fields.items() if k not in ENVELOPE})
    )
    return content_digest, sample_json(fields | {"digest": content_digest})


def archive_binding(w):
    return Binding.model_validate_json(
        canonical_json(
            w.binding.model_dump(mode="json")
            | {"input": "json_array", "valid_from": "start", "valid_until": "end"}
        )
    )


class WholeDocumentJsonParser(DocumentParser):
    """Validate the JSON document and retain its complete original text in one untrusted segment."""

    def _text(self, text):
        json_depth(text, self.limits.depth)
        json.loads(text)
        yield "json:", text


async def ingest_archive(w, source):
    def factory(config):
        default = json_factory(config)
        return WholeDocumentJsonParser(default.name, default.limits)

    plugin = Plugin(json_factory.manifest, factory)
    await Ingestion(w.sources, parsers={"json": plugin}).run(w.world.request(), source)


@pytest.mark.parametrize(
    "whole_document", [False, True], ids=["standard-parser", "whole-document-parser"]
)
async def test_history_json_projects_through_the_registered_array_binding(
    world, tmp_path, whole_document
):
    w = await Workshop(world).install()
    base = world.database.clock.now() - timedelta(days=3)
    rows = [archived_input(base, number) for number in range(2)]
    folder = tmp_path / "source"
    folder.mkdir()
    file = folder / "archive.json"
    file.write_bytes(sample_json(rows))
    source = await local_source(w, folder, ["kiln"], ["inspection"])
    await w.catalogue.register_binding(world.request(), source, archive_binding(w))
    if whole_document:
        await ingest_archive(w, source)
    else:
        await w.ingest(source)
    assert await w.derive(source) == 1
    known = w.later()
    for number, row in enumerate(rows):
        result = await w.resolve("kiln", "inspection", datetime.fromisoformat(row["start"]), known)
        assert result.kind == "fact" and result.value == number
        async with transaction(world.database.store, world.ctx, False) as unit:
            record = await (await unit.repository(Evidence)).get(result.witnesses[0])
            obj = await (await unit.repository(InformationObject)).get(record.object_ref)
        assert record.locator == f"archive.json#/{number}"
        assert obj.provenance.source == source and obj.provenance.content_digest == byte_address(
            file.read_bytes()
        )


@pytest.mark.parametrize("block", range((ARCHIVED_COUNT + PER_FILE - 1) // PER_FILE))
def test_each_scale_archive_wire_round_trips_through_the_registered_model(block):
    fixture = Path(__file__).resolve().parents[1] / "catalog" / "wp05-catalogue-wire.json"
    template = json.loads(fixture.read_bytes())["Evidence"]
    now = datetime(2025, 1, 1, tzinfo=UTC)
    base = now - timedelta(days=5001)
    ids = IdGenerator(ControllableClock(now))
    for number in range(block * PER_FILE, min((block + 1) * PER_FILE, ARCHIVED_COUNT)):
        row = archived_input(base, number)
        locator = f"history-{block}.json#/{number % PER_FILE}"
        content_digest, encoded = archived_wire(
            template, template["object_ref"], locator, row, ids.new("evd"), now
        )
        record = Evidence.model_validate_json(encoded)
        assert wire(record) == encoded and record.digest == content_digest
        assert record.locator == locator and record.conclusion == str(number)
        assert record.validity.valid_from == datetime.fromisoformat(row["start"])
        assert record.validity.valid_until == datetime.fromisoformat(row["end"])


async def test_governed_resolve_on_five_thousand_records(world, tmp_path, request):
    w = await Workshop(world).install()
    ref = await w.source({"sample": finding()}, ["kiln"], "inspection")
    await w.ingest(ref)
    assert await w.derive(ref) == 1
    now = world.database.clock.now()
    expected = await w.resolve("kiln", "inspection", now, now)
    assert expected.kind == "fact"
    # The independent block tests validate every historical wire. This item times the governed
    # call against all records and also reads the oldest record and the ends of each source file.
    base = now - timedelta(days=5001)
    archives = {}
    for number in range(ARCHIVED_COUNT):
        archives.setdefault(f"history-{number // PER_FILE}", []).append(
            archived_input(base, number)
        )
    folder = tmp_path / "history"
    folder.mkdir()
    for name, rows in archives.items():
        (folder / f"{name}.json").write_bytes(sample_json(rows))
    archive = await local_source(w, folder, ["kiln"], ["inspection"])
    await w.catalogue.register_binding(world.request(), archive, archive_binding(w))
    await ingest_archive(w, archive)
    async with transaction(world.database.store, world.ctx) as unit:
        original = await (await unit.repository(Evidence)).get(expected.witnesses[0])
        common = original.model_dump(mode="json", exclude={"digest"})
        key = binding_key(archive, w.key)
        history = catalogue_indexes["catalogue_evidence"]
        positions = catalogue_indexes["catalogue_positions"]
        objects = await (await unit.repository(InformationObject)).list()
        claim = claim_key(("kiln",), "inspection")
        for obj in objects:
            if obj.provenance.source != archive:
                continue
            locator = obj.provenance.locator
            source_rows = archives[locator.removesuffix(".json")]
            ref_values = {
                "kind": "information",
                "id": obj.id,
                "tenant": obj.tenant,
                "revision": obj.revision,
            }
            revision_rows, index_rows = [], []
            for index, row in enumerate(source_rows):
                identifier = world.service.ids.new("evd")
                content_digest, encoded = archived_wire(
                    common, ref_values, f"{locator}#/{index}", row, identifier, now
                )
                if index in (0, len(source_rows) - 1):
                    assert wire(Evidence.model_validate_json(encoded)) == encoded
                revision_rows.append(
                    {
                        "tenant": world.ctx.tenant,
                        "model": "Evidence",
                        "identifier": identifier,
                        "revision": 1,
                        "digest": content_digest,
                        "wire": encoded,
                        "wire_digest": byte_address(encoded),
                        "state": None,
                    }
                )
                index_rows.append(
                    {
                        "tenant": world.ctx.tenant,
                        "identifier": identifier,
                        "binding": key,
                        "object_id": obj.id,
                        "claim": claim,
                        "predicate": "inspection",
                        "recorded_at": micros(now),
                        "valid_from": micros(datetime.fromisoformat(row["start"])),
                        "valid_until": micros(datetime.fromisoformat(row["end"])),
                    }
                )
            await unit.scope.db.execute(insert(revisions), revision_rows)
            await unit.scope.db.execute(insert(history), index_rows)
            await unit.scope.db.execute(
                insert(positions).values(
                    tenant=obj.tenant, binding=key, subject=obj.id, sequence=1, withheld=False
                )
            )
        assert await (await unit.repository(Evidence)).count() == 5000
    assert (await w.resolve("kiln", "inspection", base, now)).value == 0
    checkpoints = sorted({0, ARCHIVED_COUNT - 1, *range(PER_FILE - 1, ARCHIVED_COUNT, PER_FILE)})
    sampled = await w.catalogue.resolve_history(
        world.request(),
        tuple(("kiln", "inspection", base + timedelta(days=n), now) for n in checkpoints),
    )
    assert [answer.value for answer in sampled] == checkpoints
    statements = []

    def observe(connection, cursor, statement, parameters, context, many):
        if "catalogue_evidence" in statement:
            statements.append((statement, parameters))

    engine = world.database.store.engine.sync_engine
    event.listen(engine, "before_cursor_execute", observe)
    try:
        start = perf_counter()
        actual = await w.resolve("kiln", "inspection", now, now)
        elapsed = perf_counter() - start
        print(f"{world.database.name} governed query over 5000 records: {elapsed:.3f} seconds")
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert actual == expected and elapsed < 5.0, f"Resolution took {elapsed:.3f}s"
    assert len(statements) == 1
    assert all(
        field in statements[0][0]
        for field in (
            "catalogue_evidence.tenant",
            "catalogue_evidence.claim",
            "valid_until",
            "superseded_at",
        )
    )
    plan = await native_plan(world, statements[0])
    request.node.user_properties.append(("catalogue_native_plan", json.dumps(plan)))
    if world.database.name == "sqlite":
        # The product refreshes only retrieval-index statistics. The catalogue stays at its
        # default statistics on SQLite (issue #46).
        assert any(
            "SEARCH catalogue_evidence USING INDEX ix_catalogue_claim" in step and "claim=?" in step
            for step in plan
        ), plan
        return

    await analyze_postgres_catalogue(world)
    dense_plan = await native_plan(world, statements[0])
    request.node.user_properties.append(
        ("catalogue_native_plan_after_analyze", json.dumps(dense_plan))
    )

    rare = await w.source({"sample": finding(("press",), "inspected")}, ["press"], "inspection")
    await w.ingest(rare)
    await w.derive(rare)
    rare_claim = claim_key(("press",), "inspection")
    async with transaction(world.database.store, world.ctx, False) as unit:
        tenant_rows = history.c.tenant == world.ctx.tenant
        counts = await unit.scope.db.execute(
            select(history.c.claim, func.count()).where(tenant_rows).group_by(history.c.claim)
        )
        assert dict(counts.all()) == {claim: 5000, rare_claim: 1}
        recorded_at, valid_from = (
            await unit.scope.db.execute(
                select(history.c.recorded_at, history.c.valid_from).where(
                    tenant_rows, history.c.claim == rare_claim
                )
            )
        ).one()
    # A second derivation at the same physical clock tick can commit at a later logical time.
    as_of = now + timedelta(microseconds=max(recorded_at, valid_from) - micros(now))
    world.database.clock.set(as_of)
    await analyze_postgres_catalogue(world)
    statements.clear()
    event.listen(engine, "before_cursor_execute", observe)
    try:
        selected = await w.resolve("press", "inspection", as_of, as_of)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert selected.kind == "fact" and selected.value == "inspected"
    assert len(statements) == 1
    selective_plan = await native_plan(world, statements[0])
    request.node.user_properties.append(
        ("catalogue_selective_native_plan", json.dumps(selective_plan))
    )
    assert any(
        node.get("Index Name") == "ix_catalogue_claim" and "claim" in node.get("Index Cond", "")
        for node in plan_nodes(selective_plan)
    ), selective_plan


def plan_nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from plan_nodes(child)


async def analyze_postgres_catalogue(world):
    async with world.database.admin.begin() as connection:
        await connection.exec_driver_sql("ANALYZE catalogue_evidence")
        await connection.exec_driver_sql("ANALYZE catalogue_positions")


async def native_plan(world, governed_query):
    statement, parameters = governed_query
    postgres = world.database.name == "postgres"
    explain = "EXPLAIN (FORMAT JSON)" if postgres else "EXPLAIN QUERY PLAN"
    async with transaction(world.database.store, world.ctx, False) as unit:
        rows = (await unit.scope.db.exec_driver_sql(explain + " " + statement, parameters)).all()
    return rows[0][0][0]["Plan"] if postgres else [row[3] for row in rows]
