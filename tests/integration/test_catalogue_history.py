"""Committed notice positions, two time dimensions, witness disclosure and validation controls."""

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from eaief.adapters.storage.schema import catalogue_indexes
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import (
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
    StorageIntegrity,
)
from eaief.model import JsonObject
from eaief.ports import transaction
from eaief.services.catalog import Binding
from eaief.services.registry import TypeKey
from tests.catalog.examples import Workshop, finding

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def indices(world):
    async with transaction(world.database.store, world.ctx, False) as unit:
        return {
            name: sorted(
                (tuple(row) for row in await unit.scope.db.execute(select(table))), key=repr
            )
            for name, table in catalogue_indexes.items()
        }


async def test_overlap_correction_retraction_and_adjacent_boundaries(world):
    w = await Workshop(world).install()
    start = world.database.clock.now()
    stop = start + timedelta(days=2)
    binding = Binding.model_validate_json(
        canonical_json(
            w.binding.model_dump(mode="json") | {"valid_from": "start", "valid_until": "end"}
        )
    )

    def row(value, status="final", begins=start, ends=stop):
        return finding(value=value, status=status) | {
            "start": begins.isoformat(),
            "end": ends.isoformat() if ends else None,
        }

    original = {
        "original": row(1),
        "independent": row(2),
        "adjacent": row(3, begins=stop, ends=None),
    }
    ref = await w.source(original, ["kiln"], "inspection", binding=binding)
    await w.ingest(ref)
    assert await w.derive(ref) == 3
    conflict = await w.resolve("kiln", "inspection", start, start)
    assert conflict.kind == "conflict" and len(conflict.witnesses) == 2
    assert (
        await w.resolve("kiln", "inspection", stop - timedelta(microseconds=1), start)
    ) == conflict
    assert (await w.resolve("kiln", "inspection", stop, start)).value == 3
    assert (
        await w.resolve("kiln", "inspection", start - timedelta(microseconds=1), start)
    ).reason == "no_record"
    corrected = w.later()
    ref = await w.sources.configure(
        world.request(), ref, w.configuration(original | {"original": row(2)}), {}
    )
    await w.ingest(ref)
    assert await w.derive(ref) == 1
    assert (
        await w.resolve("kiln", "inspection", start, corrected - timedelta(microseconds=1))
        == conflict
    )
    agreement = await w.resolve("kiln", "inspection", start, corrected)
    assert agreement.kind == "fact" and agreement.value == 2 and len(agreement.witnesses) == 2
    retracted = w.later()
    ref = await w.sources.configure(
        world.request(), ref, w.configuration(original | {"original": row(2, "withdrawn")}), {}
    )
    await w.ingest(ref)
    assert await w.derive(ref) == 1 and await w.derive(ref) == 0
    retained = await w.resolve("kiln", "inspection", start, retracted)
    assert retained.kind == "fact" and retained.value == 2 and len(retained.witnesses) == 1
    assert retained.witnesses[0] in set(agreement.witnesses) & set(conflict.witnesses)
    assert await w.resolve("kiln", "inspection", start, corrected) == agreement
    assert await w.resolve("kiln", "inspection", start, start) == conflict
    before = await indices(world)
    chain = await world.chain()
    assert await w.resolve("kiln", "inspection", start, retracted) == retained
    assert await world.chain() == chain + 1 and await indices(world) == before
    with pytest.raises(InvalidValue):
        await w.resolve("kiln", "inspection", start, retracted + timedelta(microseconds=1))
    assert (await w.resolve("kiln", "inspection", stop + timedelta(days=1), retracted)).value == 3


async def test_acl_and_classification_check_the_whole_conflict(world, monkeypatch):
    from eaief.ports.source_manifest import ManifestEntry

    w = await Workshop(world).install()
    viewer = world.target("other_registered", "pri")
    await world.identity.create_principal(
        world.request(), viewer, "Inspector", attributes=JsonObject({"clearance": "internal"})
    )
    raw_metadata = ManifestEntry.document

    def metadata(self):
        row = raw_metadata(self).unpack()
        if self.locator == "private.json":
            row["metadata"]["acl"] = [viewer.id]
            row["metadata"]["classification"] = "internal"
        else:
            row["metadata"]["classification"] = "public"
        return JsonObject(row)

    monkeypatch.setattr(ManifestEntry, "document", metadata)
    ref = await w.source(
        {"public": finding(value="approved"), "private": finding(value="denied")},
        ["kiln"],
        "inspection",
        ceiling="internal",
    )
    await w.ingest(ref)
    assert await w.derive(ref) == 2
    now = world.database.clock.now()
    limited = await w.resolve("kiln", "inspection", now, now)
    assert (limited.kind, limited.reason, len(limited.witnesses)) == ("unknown", "restricted", 1)
    forged = replace(
        world.request(), attributes={"clearance": "restricted"}, roles=frozenset({viewer.id})
    )
    assert await w.catalogue.resolve(forged, "kiln", "inspection", now, now) == limited
    allowed = await w.catalogue.resolve(
        replace(world.request(), principal=viewer.id), "kiln", "inspection", now, now
    )
    assert allowed.kind == "conflict" and len(allowed.witnesses) == 2
    (hidden,) = set(allowed.witnesses) - set(limited.witnesses)
    assert hidden.id not in limited.model_dump_json() and "denied" not in limited.model_dump_json()

    # Isolate each restriction: sufficient clearance with no ACL membership, then ACL membership
    # without sufficient clearance on the same witness.
    outsider = world.target("other_registered", "pri")
    await world.identity.create_principal(
        world.request(), outsider, "Supervisor", attributes=JsonObject({"clearance": "restricted"})
    )
    assert (
        await w.catalogue.resolve(
            replace(world.request(), principal=outsider.id), "kiln", "inspection", now, now
        )
        == limited
    )
    await world.install(
        {"id": "inspect", "effect": "permit", "action": "catalogue.resolve"},
        lattice={"default": "public", "levels": {"public": [], "internal": []}},
    )
    assert (
        await w.catalogue.resolve(
            replace(world.request(), principal=viewer.id), "kiln", "inspection", now, now
        )
    ).reason == "restricted"


async def test_withholding_replay_rollback_and_restoration_keep_the_historical_control(
    world, monkeypatch
):
    from eaief.adapters.storage.catalogue import SQLCatalogueData

    w = await Workshop(world).install()
    records = {"tracked": finding(), "sibling": finding(subjects=("lamp",), value="separate")}
    ref = await w.source(records, ["kiln", "lamp"], "inspection")
    await w.ingest(ref)
    now = world.database.clock.now()
    assert await w.derive(ref) == 2
    original = await w.resolve("kiln", "inspection", now, now)
    sibling = await w.resolve("lamp", "inspection", now, now)
    assert original.kind == sibling.kind == "fact"
    w.later()
    malformed = w.configuration(records).unpack()
    malformed["records"]["tracked.json"] = "{bad json"
    ref = await w.sources.configure(world.request(), ref, JsonObject(malformed), {})
    await w.ingest(ref)
    # The source head closes the disclosure window even before the consumer reaches its notice.
    assert (await w.resolve("kiln", "inspection", now, now)).reason == "witness_withheld"
    before = await indices(world)
    advance = SQLCatalogueData.advance

    async def interrupt(*args):
        await advance(*args)
        raise OSError("Interrupted catalogue writer.")

    with monkeypatch.context() as patch:
        patch.setattr(SQLCatalogueData, "advance", interrupt)
        with pytest.raises(OSError):
            await w.derive(ref)
    assert await indices(world) == before
    assert await w.derive(ref) == 1
    assert await w.resolve("lamp", "inspection", now, now) == sibling
    withheld = await w.resolve("kiln", "inspection", now, now)
    assert withheld.reason == "witness_withheld" and not withheld.witnesses
    w.later()
    ref = await w.sources.configure(world.request(), ref, w.configuration(records), {})
    await w.ingest(ref)
    assert (await w.resolve("kiln", "inspection", now, now)).reason == "witness_withheld"
    assert await w.derive(ref) == 1 and await w.derive(ref) == 0
    assert await w.resolve("kiln", "inspection", now, now) == original
    assert await w.resolve("lamp", "inspection", now, now) == sibling


async def test_binding_and_provenance_refusals_with_valid_controls(world, monkeypatch):
    w = await Workshop(world).install()
    ref = await w.source({"one": finding()}, ["kiln"], "inspection")
    await w.catalogue.register_binding(world.request(), ref, w.binding)
    for field in ("absent", "subjects"):
        changed = Binding.model_validate_json(
            canonical_json(w.binding.model_dump(mode="json") | {"status": field})
        )
        with pytest.raises(InvalidValue):
            await w.catalogue.register_binding(world.request(), ref, changed)
    changed = Binding.model_validate_json(
        canonical_json(w.binding.model_dump(mode="json") | {"input": "json_array"})
    )
    with pytest.raises(StorageConflict):
        await w.catalogue.register_binding(world.request(), ref, changed)
    with pytest.raises(InvalidValue):
        await w.catalogue.derive(world.request(), ref, w.key, 0)
    with pytest.raises(MissingRecord):
        await w.catalogue.derive(
            world.request(), ref, TypeKey(tenant=world.ctx.tenant, name="absent", version="1.0")
        )
    ordinary = world.target("other_registered", "pri")
    await world.identity.create_principal(world.request(), ordinary, "Reader")
    with pytest.raises(PolicyDenied):
        await w.catalogue.register_binding(
            replace(world.request(), principal=ordinary.id), ref, w.binding
        )
    await w.ingest(ref)
    before = await indices(world)

    async def damaged(*args):
        return b"other content"

    with monkeypatch.context() as change:
        change.setattr(w.sources.archive.blobs, "get_in_unit", damaged)
        with pytest.raises(StorageIntegrity):
            await w.derive(ref)
    assert await indices(world) == before
    assert await w.derive(ref) == 1
    now = world.database.clock.now()
    assert (await w.resolve("kiln", "inspection", now, now)).value == "sealed"


async def test_registered_definition_array_resolves_without_a_semantic_model(world):
    w = await Workshop(world).install()
    now = world.database.clock.now()
    later = now + timedelta(days=1)
    key = TypeKey(tenant=world.ctx.tenant, name="eaief.definition", version="1.0")
    spec = Binding(
        type_key=key,
        input="json_array",
        subjects="subjects",
        predicate="predicate",
        conclusion="conclusion",
        status="status",
        valid_from="valid_from",
        valid_until="valid_until",
    )
    base = {"subjects": ["sample-count"], "predicate": "definition", "status": "final"}
    rows = [
        base
        | {
            "conclusion": {"terms": ["accepted", "provisional"]},
            "valid_from": now.isoformat(),
            "valid_until": later.isoformat(),
        },
        base | {"conclusion": {"terms": ["accepted"]}, "valid_from": later.isoformat()},
    ]
    ref = await w.source({"terms": rows}, ["sample-count"], "definition", binding=spec)
    await w.ingest(ref)
    assert await w.catalogue.derive(world.request(), ref, key) == 1
    assert (await w.resolve("sample-count", "definition", now, now)).value == {
        "terms": ["accepted", "provisional"]
    }
    assert (await w.resolve("sample-count", "definition", later, now)).value == {
        "terms": ["accepted"]
    }
    assert (await w.resolve("absent-metric", "definition", now, now)).reason == "no_record"


async def test_malformed_binding_update_withholds_only_its_dependent_and_replays_at_recovery(world):
    w = await Workshop(world).install()
    records = {"tracked": finding(), "sibling": finding(subjects=("lamp",), value="separate")}
    ref = await w.source(records, ["kiln", "lamp"], "inspection")
    await w.ingest(ref)
    assert await w.derive(ref) == 2
    now = world.database.clock.now()
    original = await w.resolve("kiln", "inspection", now, now)
    assert original.kind == "fact"
    w.later()
    ref = await w.sources.configure(
        world.request(),
        ref,
        w.configuration(records | {"tracked": finding(status="unreviewed")}),
        {},
    )
    await w.ingest(ref)
    assert await w.derive(ref) == 1
    assert (await w.resolve("kiln", "inspection", now, now)).reason == "witness_withheld"
    assert (await w.resolve("lamp", "inspection", now, now)).value == "separate"
    w.later()
    ref = await w.sources.configure(world.request(), ref, w.configuration(records), {})
    await w.ingest(ref)
    assert await w.derive(ref) == 1
    assert await w.resolve("kiln", "inspection", now, now) == original


async def test_evidence_and_notices_rollback_and_retry_with_the_same_request(world, monkeypatch):
    from eaief.adapters.storage.catalogue import SQLCatalogueData
    from eaief.adapters.storage.schema import outbox
    from eaief.model import Evidence, Validation

    w = await Workshop(world).install()
    ref = await w.source({"original": finding()}, ["kiln"], "inspection")
    await w.ingest(ref)
    ctx = world.request()

    async def domain():
        async with transaction(world.database.store, world.ctx, False) as unit:
            return (
                await (await unit.repository(Evidence)).count(),
                await (await unit.repository(Validation)).count(),
                tuple(
                    await unit.scope.db.scalars(
                        select(outbox.c.event_id)
                        .where(outbox.c.subject.startswith("val_", autoescape=True))
                        .order_by(outbox.c.event_id)
                    )
                ),
            )

    before = await domain()
    put = SQLCatalogueData.advance

    async def stop(*args):
        await put(*args)
        raise OSError("Interrupted before commit.")

    with monkeypatch.context() as patch:
        patch.setattr(SQLCatalogueData, "advance", stop)
        with pytest.raises(OSError):
            await w.catalogue.derive(ctx, ref, w.key)
    assert await domain() == before
    assert await w.catalogue.derive(ctx, ref, w.key) == 1
    after = await domain()
    assert (after[0] - before[0], after[1] - before[1], len(after[2]) - len(before[2])) == (1, 2, 2)
    assert await w.catalogue.derive(ctx, ref, w.key) == 1 and await domain() == after
    # A second revision at the very same recording instant cannot produce an empty interval.
    ref = await w.sources.configure(
        world.request(), ref, w.configuration({"original": finding(value="open")}), {}
    )
    await w.ingest(ref)
    with pytest.raises(StorageConflict):
        await w.derive(ref)
    assert await domain() == after
    first = world.database.clock.now()
    later = w.later()
    assert await w.derive(ref) == 1
    assert (await w.resolve("kiln", "inspection", first, first)).value == "sealed"
    assert (await w.resolve("kiln", "inspection", first, later)).value == "open"
