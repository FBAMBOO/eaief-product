import json
from datetime import timedelta

import pytest

from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict, StorageError
from eaief.model import (
    CONTRACT_MODELS,
    ContextItem,
    ContextPackage,
    EmbeddingSegment,
    JsonObject,
    ModelObservation,
    OriginalPrompt,
    Revision,
    Value,
)
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.ports.testing import StorageExample, store_kit
from tests.oracles.context import package_digest
from tests.policy.examples import permit
from tests.storage.examples import Examples, context, reference

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.contract,
    pytest.mark.ac("WP03-A1"),
    pytest.mark.case("store-port"),
]


async def test_store_conformance(database):
    ctx = context()
    ex = Examples(database.clock, ctx)
    record = ex.prompt()
    await store_kit.check_behaviour(
        database.store,
        StorageExample(
            ctx,
            context("studio"),
            record,
            reference(record),
            ex.command(),
            ex.event(),
            ex.audit(None),
        ),
    )


def retag(value, old, new):
    if isinstance(value, dict):
        return {
            k: new if k == "tenant" and v == old else retag(v, old, new)
            for k, v in value.items()
            if k != "digest"
        }
    if isinstance(value, list):
        return [retag(item, old, new) for item in value]
    return value


async def store_context_forms(unit, world, generated):
    """Round-trip the current full shape and construct a distinct historical wire control."""
    segment = EmbeddingSegment(
        object_ref=world.target("information", "obj"), locator="json:/finding"
    )
    item = ContextItem(
        evidence=world.target("evidence", "evd"),
        citation=segment.model_dump_json(),
        text="Current inspection result",
        pinned=True,
        untrusted=True,
        classification=generated.classification,
        object_ref=segment.object_ref,
        locator=segment.locator,
        kind="evidence",
        standing=("final",),
    )
    data = generated.model_dump(mode="json", exclude={"digest", "content_digest", "predecessor"})
    data.update(id=world.target("context", "ctx").id, items=[item.model_dump(mode="json")])
    data["content_digest"] = package_digest(ContextPackage.model_validate_json(json.dumps(data)))
    package = ContextPackage.model_validate_json(json.dumps(data))
    store = await context_data(unit)
    await store.append(package)
    ref = context_ref(package)
    assert await store.get(ref) == package
    original = generated.model_dump(
        mode="json",
        include={
            "id",
            "revision",
            "tenant",
            "created_at",
            "created_by",
            "task",
            "tokens",
            "classification",
            "egress_decision",
        },
    )
    original["items"] = [
        item.model_dump(
            mode="json",
            include={
                "evidence",
                "citation",
                "pinned",
                "untrusted",
                "classification",
                "compression",
            },
        )
        | {"text": "Historical inspection result"}
    ]
    legacy = ContextPackage.model_validate_json(json.dumps(original))
    return legacy, ref


async def test_every_registered_aggregate_round_trips(database, world):
    from eaief.adapters.storage.records import KINDS
    from eaief.kernel.refs import Ref
    from tests.unit.test_revision_digest import example_json

    ctx = world.ctx
    destination = world.target(prefix="dst")
    await world.install(permit("egress.*"), destinations={destination.id: "public"})
    decision = await world.service.enforce(
        world.request(),
        "egress.model",
        destination,
        attributes=JsonObject({"classification": "public"}),
    )
    records = []
    stored_context = None
    async with transaction(database.store, ctx) as unit:
        for model in CONTRACT_MODELS:
            if not issubclass(model, Revision):
                continue
            # The existing independent v3 wire generator supplies a valid full record per type.
            data = json.loads(example_json(model))
            if model is ModelObservation:
                data["egress_decision"] = {
                    "kind": "policy_decision",
                    "tenant": decision.tenant,
                    "id": decision.id,
                    "revision": decision.revision,
                }
            record = model.model_validate_json(
                json.dumps(retag(data, data["tenant"], ctx.tenant) | {"revision": 1})
            )
            if isinstance(record, ContextPackage):
                record, stored_context = await store_context_forms(unit, world, record)
            repo = await unit.repository(model)
            await repo.append(record, 0)
            ref = Ref(KINDS.get(model.prefix, "other_registered"), record.id, 1, ctx.tenant)
            assert await repo.get(ref) == record
            records.append((model, record.id, ref))
    async with transaction(database.store, context("studio"), write=False) as unit:
        assert stored_context is not None
        with pytest.raises(MissingRecord):
            await (await context_data(unit)).get(stored_context)
        for model, identifier, ref in records:
            repo = await unit.repository(model)
            assert (
                await repo.count() == 0
                and await repo.list() == await repo.history(identifier) == ()
            )
            with pytest.raises(MissingRecord):
                await repo.get(ref)


async def test_lease_fences_and_transaction_boundaries(database):
    ctx = context()
    ref = reference(Examples(database.clock, ctx).prompt())
    async with transaction(database.store, ctx) as unit:
        leases = await unit.leases()
        first = await leases.acquire(ref, "first", 1)
    with pytest.raises(StorageConflict):
        async with transaction(database.store, ctx) as unit:
            await (await unit.leases()).acquire(ref, "other", 10)
    with pytest.raises(InvalidValue):
        async with transaction(database.store, context("studio")) as unit:
            await (await unit.leases()).acquire(ref, "first", 1)
    database.clock.advance(timedelta(seconds=2))
    async with transaction(database.store, ctx) as unit:
        current = await (await unit.leases()).acquire(ref, "other", 10)
        assert current.fence == first.fence + 1
    with pytest.raises(StorageConflict):
        async with transaction(database.store, ctx) as unit:
            await (await unit.leases()).release(first)
    with pytest.raises(StorageError):
        async with transaction(database.store, ctx, write=False) as unit:
            await (await unit.leases()).release(current)
    async with transaction(database.store, ctx) as unit:
        await (await unit.leases()).release(current)
        with pytest.raises(InvalidValue):
            await unit.repository(Value)
        repo = await unit.repository(OriginalPrompt)
    with pytest.raises(StorageError):
        await repo.count()
    with pytest.raises(StorageError):
        await unit.commit()


async def test_read_validates_custom_payloads_against_the_authoritative_tenant_registry(
    database, monkeypatch
):
    from asyncio import CancelledError

    from sqlalchemy.exc import SQLAlchemyError

    from eaief.adapters.storage import SQLStore, records
    from eaief.kernel.errors import OperationTimeout, StorageIntegrity
    from eaief.kernel.refs import Ref
    from eaief.model import InformationObject, JsonObject, PayloadRegistry, TypeDefinition
    from tests.unit.test_revision_digest import example_json

    ctx = context()
    ex = Examples(database.clock, ctx)
    definition = TypeDefinition(
        **ex.envelope("typ"),
        type_id="workshop-reading",
        payload_schema=JsonObject(
            {
                "type": "object",
                "required": ["reading"],
                "properties": {"reading": {"type": "integer"}},
            }
        ),
    )
    registry = PayloadRegistry(definition)
    data = json.loads(example_json(InformationObject))
    data = retag(data, data["tenant"], ctx.tenant)
    data.update(
        revision=1,
        payload={"type_id": definition.type_id, "type_revision": 1, "content": {"reading": 3}},
    )
    record = InformationObject.model_validate_json(json.dumps(data), context=registry)
    ref = Ref("information", record.id, 1, ctx.tenant)
    store = SQLStore(database.store.engine, database.clock, registry=registry)
    async with transaction(store, ctx) as unit:
        await (await unit.repository(InformationObject)).append(record, 0)
    async with transaction(database.store, ctx, write=False) as unit:
        repo = await unit.repository(InformationObject)
        assert await repo.get_many((ref,)) == {}
        with pytest.raises(StorageIntegrity):
            await repo.get(ref)
    async with transaction(store, ctx, write=False) as unit:
        assert await (await unit.repository(InformationObject)).get(ref) == record

    # Only bad rows are optional. Registry I/O failures must leave the bulk read.
    for fault, expected in (
        (OperationTimeout, OperationTimeout),
        (CancelledError, CancelledError),
        (OSError, StorageError),
        (SQLAlchemyError, StorageError),
    ):

        async def fail(*args, fault=fault):
            raise fault("Registry unavailable.")

        monkeypatch.setattr(records, "payload_registry", fail)
        with pytest.raises(expected):
            async with transaction(store, ctx, write=False) as unit:
                await (await unit.repository(InformationObject)).get_many((ref,))


async def test_feedback_reference_must_have_the_registered_kind(database):
    from dataclasses import replace

    from eaief.kernel.refs import Ref
    from eaief.model import Feedback
    from tests.unit.test_revision_digest import example_json

    raw = json.loads(example_json(Feedback))
    ctx = context(raw["tenant"])
    record = Feedback.model_validate_json(json.dumps(raw | {"revision": 1}))
    ref = Ref("feedback", record.id, 1, ctx.tenant)
    async with transaction(database.store, ctx) as unit:
        repo = await unit.repository(Feedback)
        await repo.append(record, 0)
        assert await repo.get(ref) == record
        with pytest.raises(MissingRecord):
            await repo.get(replace(ref, kind="other_registered"))


async def test_bulk_reader_matches_exact_revisions(database):
    """The optional map and ordered fallback together must agree with each single read."""
    from dataclasses import replace

    from eaief.ports.storage import BulkReader
    from tests.storage.examples import changed

    ctx = context()
    ex = Examples(database.clock, ctx)
    first = ex.prompt()
    second = changed(first, revision=2, text="New reading")
    records = (first, second, *(ex.prompt() for _ in range(101)))
    refs = tuple(map(reference, records))
    foreign = replace(refs[0], tenant="studio")
    async with transaction(database.store, context("studio")) as unit:
        repo = await unit.repository(OriginalPrompt)
        await repo.append(changed(first, tenant="studio", text="Separate reading"), 0)
    async with transaction(database.store, ctx) as unit:
        repo = await unit.repository(OriginalPrompt)
        for row in records:
            await repo.append(row, row.revision - 1)
    async with transaction(database.store, ctx, write=False) as unit:
        repo = await unit.repository(OriginalPrompt)
        assert isinstance(repo, BulkReader)
        missing = replace(refs[0], revision=3)
        other_kind = replace(refs[1], kind="plan")
        assert await repo.get_many(()) == {}
        inputs = (foreign, *refs, missing, refs[0], other_kind)
        hits = await repo.get_many(inputs)
        assert hits.keys() <= set(refs)
        for key, row in zip(refs, records, strict=True):
            actual = hits[key] if key in hits else await repo.get(key)
            assert actual == await repo.get(key) == row
        for key in (missing, other_kind, foreign):
            assert await repo.get_many((key,)) == {}
            with pytest.raises(MissingRecord):
                await repo.get(key)
