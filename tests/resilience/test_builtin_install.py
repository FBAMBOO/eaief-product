"""Physical visibility of each first-install step and the contents of the existing registry."""

import json
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from eaief.adapters.storage.registry import SQLInitialTypes
from eaief.adapters.storage.schema import outbox, revisions, source_indexes
from eaief.kernel.canonical import digest
from eaief.kernel.errors import CommitOutcomeUnknown
from eaief.kernel.ids import IdGenerator
from eaief.model.payloads import registered_builtins
from eaief.ports import transaction
from eaief.services.registry import TypeKey, TypeRegistry
from tests.policy.examples import permit
from tests.resilience.admin_commit import expiry_at, observations

pytestmark = [pytest.mark.anyio, pytest.mark.resilience]


async def read_registry(world):
    """Open a new physical connection and read each table independently of the service."""
    await world.database.store.engine.dispose()
    tenant = world.ctx.tenant
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        db = unit.scope.db
        table = source_indexes["type_versions"]
        indexes = [
            [owner, key, json.loads(raw)]
            for owner, key, raw in await db.execute(
                select(table.c.owner, table.c.key, table.c.document)
                .where(table.c.tenant == tenant)
                .order_by(table.c.owner, table.c.key)
            )
        ]
        rows = await db.execute(
            select(
                revisions.c.model,
                revisions.c.identifier,
                revisions.c.revision,
                revisions.c.digest,
                revisions.c.wire,
            )
            .where(
                revisions.c.tenant == tenant,
                revisions.c.model.in_(("TypeDefinition", "Validation")),
            )
            .order_by(revisions.c.model, revisions.c.identifier)
        )
        definitions, validations = {}, {}
        for model, ident, revision, stored_digest, raw in rows:
            doc = json.loads(raw)
            assert (doc["id"], doc["tenant"], doc["revision"], doc["digest"]) == (
                ident,
                tenant,
                revision,
                stored_digest,
            )
            content = {
                k: v
                for k, v in doc.items()
                if k not in {"id", "tenant", "revision", "created_at", "created_by", "digest"}
            }
            assert digest(content) == stored_digest
            if model == "TypeDefinition":
                assert doc["type_id"] not in definitions
                definitions[doc["type_id"]] = [ident, revision, stored_digest]
            else:
                validations[ident] = [doc["target"], doc["outcome"]]
        notices = {}
        for ident, subject, sequence, raw in await db.execute(
            select(outbox.c.event_id, outbox.c.subject, outbox.c.sequence, outbox.c.wire).where(
                outbox.c.tenant == tenant
            )
        ):
            evt = json.loads(raw)
            if evt["type"] == "eaief.validation.completed.v1":
                assert subject == evt["subject"] and evt["tenant"] == tenant
                notices[ident] = [subject, sequence, evt["data"]["record"], evt["data"]["evidence"]]
    return {
        "types": definitions,
        "indexes": indexes,
        "validations": validations,
        "notices": notices,
    }


def assert_complete(rows, tenant, names):
    types = rows["types"]
    assert set(types) == names
    indexes = rows["indexes"]
    assert {(owner, key) for owner, key, entry in indexes} == {
        (name, key) for name in names for key in ("latest", "r/1", "v/1.0")
    }
    assert len(indexes) == 3 * len(names)
    heads = {owner: entry for owner, key, entry in indexes if key == "latest"}
    for name, _key, entry in indexes:
        assert entry == heads[name]
        assert [entry["identifier"], entry["revision"]] == types[name][:2]
        assert entry["version"] == "1.0"
    targets = {
        ident: {"kind": "type_registration", "id": ident, "revision": 1, "tenant": tenant}
        for ident, rev, address in types.values()
    }
    validations = rows["validations"]
    assert len(validations) == len(targets) == len(names)
    assert {target["id"] for target, outcome in validations.values()} == targets.keys()
    assert all(
        target == targets[target["id"]] and outcome == "passed"
        for target, outcome in validations.values()
    )
    assert len(rows["notices"]) == len(names)
    assert {entry[0] for entry in rows["notices"].values()} == validations.keys()
    for val, sequence, ref, evidence in rows["notices"].values():
        assert sequence == 1 and ref == {
            "kind": "validation",
            "id": val,
            "revision": 1,
            "tenant": tenant,
        }
        assert evidence == [validations[val][0]]


class Interrupted(Exception):
    pass


@contextmanager
def interrupt_after(monkeypatch, point):
    latest = SQLInitialTypes.latest
    execute, commit = AsyncConnection.execute, AsyncConnection.commit
    writer = None
    reached = []

    def interrupt(name):
        if point == name:
            reached.append(name)
            raise Interrupted(name)

    async def read(batch, names):
        nonlocal writer
        rows = await latest(batch, names)
        writer = batch.scope.db
        interrupt("read")
        return rows

    async def write(db, stmt, parameters=None, **options):
        result = await execute(db, stmt, parameters, **options)
        if db is writer and getattr(stmt, "is_insert", False) and isinstance(parameters, list):
            name = stmt.table.name
            if name == "revisions":
                name = parameters[0]["model"]
            interrupt(name)
        return result

    async def finish(db):
        if db is writer:
            interrupt("before-native")
        return await commit(db)

    with monkeypatch.context() as patch:
        patch.setattr(SQLInitialTypes, "latest", read)
        patch.setattr(AsyncConnection, "execute", write)
        patch.setattr(AsyncConnection, "commit", finish)
        yield reached


@pytest.mark.parametrize(
    "point",
    [
        "read",
        "TypeDefinition",
        "type_versions",
        "Validation",
        "outbox",
        "before-native",
        "after-native",
    ],
)
async def test_interrupted_install_and_repeat(world, monkeypatch, request, point):
    registry = TypeRegistry(world.service)
    ctx = world.request()
    names = {name for name, _ in registered_builtins()}
    assert len(names) == 34
    if point == "after-native":
        with expiry_at(
            monkeypatch, "administrative-request", point, world.service.timeout
        ) as reached:
            with pytest.raises(CommitOutcomeUnknown) as caught:
                await registry.install_builtins(ctx)
        assert reached == [False]
    else:
        with interrupt_after(monkeypatch, point) as reached, pytest.raises(Interrupted) as caught:
            await registry.install_builtins(ctx)
        assert reached == [point]
    first = await read_registry(world)
    assert_complete(first, ctx.tenant, names if point == "after-native" else set())
    result = await registry.install_builtins(ctx)
    assert result is None
    repeated = await read_registry(world)
    assert_complete(repeated, ctx.tenant, names)
    if point == "after-native":
        assert repeated == first
    observations(
        request,
        {"interrupted": first, "repeated": repeated},
        {"point": point, "first": type(caught.value).__name__, "repeat": result},
    )


async def test_existing_and_partly_installed_tenant(world, request):
    registry = TypeRegistry(world.service)
    await world.install(permit("type.read"))
    name = "eaief.source_document"
    key = TypeKey(tenant=world.ctx.tenant, name=name, version="1.0")
    portable = await registry.read(world.request(), key)
    assert await registry.register(world.request(), key, portable.definition) == portable
    partial = await read_registry(world)
    assert_complete(partial, world.ctx.tenant, {name})
    result = await registry.install_builtins(world.request())
    complete = await read_registry(world)
    assert_complete(complete, world.ctx.tenant, {n for n, _ in registered_builtins()})
    for group in ("types", "validations", "notices"):
        assert all(complete[group][k] == v for k, v in partial[group].items())
    assert all(row in complete["indexes"] for row in partial["indexes"])
    repeat = await registry.install_builtins(world.request())
    unchanged = await read_registry(world)
    assert unchanged == complete and result is repeat is None
    observations(
        request,
        {"partial": partial, "complete": complete, "repeat": unchanged},
        {"install": result, "existing": repeat},
    )


@pytest.fixture
def reference_ids(monkeypatch):
    # Start the fixture tenant and its later install from reproducible UUIDv7 sequences.
    monkeypatch.setattr("eaief.kernel.ids.randbits", lambda bits: 31337)


@pytest.mark.usefixtures("reference_ids")
async def test_addresses_and_content_match_58618a4(world, request):
    await world.install(permit("type.read"))
    world.database.clock.advance(timedelta(seconds=10))
    world.service.ids = IdGenerator(world.database.clock)
    registry = TypeRegistry(world.service)
    ctx = world.request()
    result = await registry.install_builtins(ctx)
    raw = await read_registry(world)
    names = {name for name, schema in registered_builtins()}
    assert_complete(raw, ctx.tenant, names)
    returned = {}
    for name in sorted(names):
        key = TypeKey(tenant=ctx.tenant, name=name, version="1.0")
        item = await registry.read(world.request(), key)
        assert item.key == key and item.revision == 1
        returned[name] = [item.key.model_dump(), digest(item.model_dump(mode="json"))]
    observed = {"stored": raw["types"], "resolved": returned}
    observations(request, raw, {"install": result, "resolved": returned})
    baseline = Path(__file__).with_name("builtin_addresses_58618a4.json")
    assert observed == json.loads(baseline.read_bytes())


async def test_custom_schema_checked_on_each_registration(world, monkeypatch, request):
    from jsonschema import Draft202012Validator

    from eaief.kernel.errors import InvalidValue, MissingRecord
    from eaief.model import JsonObject
    from eaief.services.registry import Definition

    await world.install(permit("type.read"))
    registry = TypeRegistry(world.service)
    calls = []
    check = Draft202012Validator.check_schema

    def observe(document, *args, **kwargs):
        calls.append(document)
        return check(document, *args, **kwargs)

    monkeypatch.setattr(Draft202012Validator, "check_schema", observe)
    delivered = []
    for valid, schema in ((True, {"type": "object"}), (False, {"type": "invented"})):
        key = TypeKey(
            tenant=world.ctx.tenant,
            name="workshop." + ("sound" if valid else "invalid"),
            version="1.0",
        )
        definition = Definition(payload_schema=JsonObject(schema))
        for _ in range(2):
            previous = calls.count(schema)
            if valid:
                stored = await registry.register(world.request(), key, definition)
                assert stored.definition == definition
                delivered.append(stored.key.name)
            else:
                with pytest.raises(InvalidValue, match="Invalid payload schema"):
                    await registry.register(world.request(), key, definition)
                delivered.append("InvalidValue")
            assert calls.count(schema) > previous
        if not valid:
            with pytest.raises(MissingRecord):
                await registry.read(world.request(), key)
    raw = await read_registry(world)
    assert_complete(raw, world.ctx.tenant, {"workshop.sound"})
    observations(request, raw, delivered)


async def test_store_without_grouped_inserts_installs_same_records(world, monkeypatch):
    class SingleRecordUnit:
        def __init__(self, unit):
            self.unit = unit

        async def source_data(self):
            return await self.unit.source_data()

        def __getattr__(self, name):
            if name == "initial_types":
                raise AttributeError(name)
            return getattr(self.unit, name)

    change = world.service.change

    async def single_record_change(ctx, action, resource, arguments, operation, **kwargs):
        async def single_record_operation(unit):
            return await operation(SingleRecordUnit(unit))

        return await change(ctx, action, resource, arguments, single_record_operation, **kwargs)

    monkeypatch.setattr(world.service, "change", single_record_change)
    await TypeRegistry(world.service).install_builtins(world.request())
    assert_complete(
        await read_registry(world), world.ctx.tenant, {n for n, _ in registered_builtins()}
    )


async def test_grouped_writer_refuses_mismatched_validation_stream(world):
    from dataclasses import replace

    from eaief.kernel.errors import InvalidValue
    from eaief.services.registry.definitions import builtin

    registry = TypeRegistry(world.service)
    ctx = world.request()
    version = builtin(TypeKey(tenant=ctx.tenant, name="eaief.definition", version="1.0"))
    _, first = registry._registration(ctx, version, world.service.ids.new("typ"))
    _, second = registry._registration(ctx, version, world.service.ids.new("typ"))
    with pytest.raises(InvalidValue, match="validation stream"):
        async with transaction(world.database.store, ctx) as unit:
            await (await unit.initial_types()).insert((replace(first, notice=second.notice),))
    assert_complete(await read_registry(world), ctx.tenant, set())
    async with transaction(world.database.store, ctx) as unit:
        await (await unit.initial_types()).insert((first,))
    assert_complete(await read_registry(world), ctx.tenant, {"eaief.definition"})
