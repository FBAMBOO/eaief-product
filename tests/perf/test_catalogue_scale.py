"""Bound the governed query over one indexed 5,000-record subject history on either store."""

import json
from datetime import timedelta
from time import perf_counter

import pytest
from sqlalchemy import event, insert

from eaief.adapters.storage.records import wire
from eaief.adapters.storage.schema import catalogue_indexes, revisions
from eaief.kernel.canonical import canonical_json
from eaief.model import Evidence
from eaief.ports import transaction
from eaief.ports.catalogue_storage import claim_key, micros
from eaief.ports.source_manifest import byte_address
from eaief.services.catalog.derivation import binding_key
from tests.catalog.examples import Workshop, finding

pytestmark = [pytest.mark.perf, pytest.mark.anyio]


async def test_governed_resolve_on_five_thousand_records(world):
    w = await Workshop(world).install()
    ref = await w.source({"sample": finding()}, ["kiln"], "inspection")
    await w.ingest(ref)
    assert await w.derive(ref) == 1
    now = world.database.clock.now()
    expected = await w.resolve("kiln", "inspection", now, now)
    assert expected.kind == "fact"
    # Set up real, ingested archive files. Bulk-loading their validated evidence keeps
    # projection throughput outside a test of read latency.
    from eaief.model import InformationObject
    from eaief.services.catalog import Binding

    base = now - timedelta(days=5001)
    archives = {}
    for number in range(4999):
        start = base + timedelta(days=number)
        archives.setdefault(f"history-{number // 500}", []).append(
            finding(value=number)
            | {"start": start.isoformat(), "end": (start + timedelta(days=1)).isoformat()}
        )
    array = Binding.model_validate_json(
        canonical_json(
            w.binding.model_dump(mode="json")
            | {"input": "json_array", "valid_from": "start", "valid_until": "end"}
        )
    )
    archive = await w.source(archives, ["kiln"], "inspection", binding=array)
    await w.ingest(archive)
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
                record = Evidence.model_validate_json(
                    json.dumps(
                        common
                        | {
                            "id": world.service.ids.new("evd"),
                            "object_ref": ref_values,
                            "locator": f"{locator}#/{index}",
                            "validity": {
                                "recorded_at": now.isoformat(),
                                "valid_from": row["start"],
                                "valid_until": row["end"],
                            },
                            "conclusion": str(row["conclusion"]),
                        }
                    )
                )
                encoded = wire(record)
                revision_rows.append(
                    {
                        "tenant": world.ctx.tenant,
                        "model": "Evidence",
                        "identifier": record.id,
                        "revision": 1,
                        "digest": record.digest,
                        "wire": encoded,
                        "wire_digest": byte_address(encoded),
                        "state": None,
                    }
                )
                index_rows.append(
                    {
                        "tenant": world.ctx.tenant,
                        "identifier": record.id,
                        "binding": key,
                        "object_id": obj.id,
                        "claim": claim,
                        "predicate": "inspection",
                        "recorded_at": micros(now),
                        "valid_from": micros(record.validity.valid_from),
                        "valid_until": micros(record.validity.valid_until),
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
    statements = []

    def observe(connection, cursor, statement, parameters, context, many):
        if "catalogue_evidence" in statement:
            statements.append(statement)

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
        field in statements[0]
        for field in (
            "catalogue_evidence.tenant",
            "catalogue_evidence.claim",
            "valid_until",
            "superseded_at",
        )
    )
