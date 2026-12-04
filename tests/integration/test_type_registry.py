"""Governed schema versions and migrations over actual tenant transactions and revision notices."""

import asyncio
import hashlib
import json
from dataclasses import replace

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import inspect, select, text

from eaief.adapters.storage.schema import metadata
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    Event,
    InformationObject,
    JsonObject,
    PayloadRegistry,
    PolicyAuditRecord,
    TypeDefinition,
    Validation,
)
from eaief.model.payloads import SOURCE_DOCUMENT, builtin_types
from eaief.ports import transaction
from eaief.services.admin import generate_key
from eaief.services.registry import Definition, TypeKey, TypeRegistry
from eaief.services.sources import Ingestion, Sources
from tests.integration.test_source_manifest import activate, stored
from tests.policy.examples import permit
from tests.sources.intake import rows
from tests.unit.test_type_registry import mapping, schema

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP05-A5"),
    pytest.mark.case("type-registry"),
]


def key(world, name, version="1.0"):
    return TypeKey(tenant=world.ctx.tenant, name=name, version=version)


def object_ref(obj):
    return Ref("information", obj.id, obj.revision, obj.tenant)


async def test_same_major_rejects_breaking_and_new_major_keeps_old_versions(world):
    await world.install(permit("type.read"))
    registry = TypeRegistry(world.service)
    original = schema({"n": "integer"}, ["n"], units=JsonObject({"n": "m"}))
    wider = schema({"n": "number", "note": "string"}, ["n"], units=JsonObject({"n": "m"}))
    different = schema({"name": "string"}, ["name"])
    first, second, invalid, major = [
        key(world, "measurement", v) for v in ("1.0", "1.1", "1.2", "2.0")
    ]
    result = await registry.register(world.request(), first, original)
    assert result.revision == 1
    minor = await registry.register(world.request(), second, wider)
    assert (minor.compatibility, minor.revision) == ("backward", 2)
    with pytest.raises(InvalidValue, match=r"same-major.*breaking"):
        await registry.register(world.request(), invalid, different)
    with pytest.raises(MissingRecord):
        await registry.read(world.request(), invalid)
    changed = await registry.register(world.request(), major, different)
    assert (changed.compatibility, changed.revision) == ("breaking", 3)
    assert await registry.read(world.request(), first) == result
    assert await registry.read(world.request(), second) == minor
    assert await registry.register(world.request(), major, different) == changed
    with pytest.raises(StorageConflict):
        await registry.register(world.request(), major, wider)

    unknown = Definition(
        payload_schema=JsonObject({"type": "object", "oneOf": [{"required": ["value"]}]})
    )
    with pytest.raises(InvalidValue, match="oneOf"):
        await registry.register(world.request(), key(world, "measurement", "2.1"), unknown)
    new = await registry.register(world.request(), key(world, "measurement", "3.0"), unknown)
    assert new.compatibility == "breaking" and "oneOf" in new.reason


async def test_all_shipped_model_types_are_addressable_and_registered_once(world):
    await world.install(permit("type.read"))
    registry = TypeRegistry(world.service)
    expected = dict(builtin_types())
    assert len(expected) == 29
    document = await registry.read(world.request(), key(world, SOURCE_DOCUMENT))
    example = document.definition.payload_schema.unpack()
    assert example["required"] == ["media_type", "segments"]
    from eaief.model import TextSegment

    properties = example["properties"]["segments"]["items"]["properties"]
    assert set(properties) == set(TextSegment.model_fields)
    assert properties["trust"]["const"] == TextSegment(locator="line:1", text="Test").trust
    expected[SOURCE_DOCUMENT] = document.definition.payload_schema
    for kind in ("entity", "definition", "equivalence"):
        name = "eaief." + kind
        definition = await registry.read(world.request(), key(world, name))
        expected[name] = definition.definition.payload_schema
        assert expected[name].unpack()["properties"]["predicate"] == {"const": kind}
    relation = await registry.read(world.request(), key(world, "eaief.relation"))
    assert relation.definition.payload_schema.unpack()["properties"]["conclusion"]["required"] == [
        "source",
        "target",
    ]
    expected["eaief.relation"] = relation.definition.payload_schema
    await registry.install_builtins(world.request())
    await registry.install_builtins(world.request())
    async with transaction(world.database.store, world.ctx, False) as unit:
        repo = await unit.repository(TypeDefinition)
        registered = await repo.list()
        assert {d.type_id: d.payload_schema for d in registered} == expected
        assert len(registered) == 34 and all(d.revision == 1 for d in registered)
        validations = await (await unit.repository(Validation)).list()
        assert len(validations) == 34
        assert {v.target.id for v in validations} == {d.id for d in registered}
        assert all(v.outcome == "passed" for v in validations)
    for name, payload_schema in expected.items():
        assert (
            await registry.read(world.request(), key(world, name))
        ).definition.payload_schema == payload_schema
    with pytest.raises(StorageConflict):
        await registry.register(
            world.request(), key(world, SOURCE_DOCUMENT), schema({"override": "string"})
        )


async def setup_migration(world):
    await world.install(permit("*"))
    registry = TypeRegistry(world.service)
    sources = Sources(world.service, {})
    source = await activate(
        world, sources, "memory", {"records": {"a.txt": "First.", "b.txt": "Second."}}
    )
    intake = Ingestion(sources)
    await intake.run(world.request(), source)
    objects = tuple([await intake.read(world.request(), source, k) for k in ("a.txt", "b.txt")])
    target = key(world, "indexed-document")
    await registry.register(
        world.request(),
        target,
        schema({"format": "string", "series": "integer"}, ["format", "series"]),
    )
    plan = mapping(
        {"op": "drop", "field": "segments"},
        {"op": "rename", "from": "media_type", "to": "format"},
        {"op": "default", "field": "series", "value": 12},
    )
    migration = await registry.register_migration(
        world.request(), key(world, SOURCE_DOCUMENT), target, plan
    )
    return registry, migration, intake, source, objects


async def snapshot(world):
    """Digest every domain row and separate only WP-04's two audit models and policy notices."""
    domain, policy, history = {}, {}, {}
    async with transaction(world.database.store, world.ctx, False) as unit:
        connection = unit.scope.db
        statements = {name: select(table) for name, table in metadata.tables.items()}
        if world.database.name == "sqlite":
            # SQLite stores lexemes in the external-content FTS5 index and its shadows.
            # Include their actual bytes in the same comparison as every other domain row.
            del statements["index_postings"]
            statements["segment_fts"] = text("SELECT rowid, lexemes FROM segment_fts")
            for suffix in ("data", "idx", "docsize", "config"):
                name = "segment_fts_" + suffix
                statements[name] = text(f"SELECT * FROM {name}")
        physical = await connection.run_sync(lambda sync: inspect(sync).get_table_names())
        assert set(physical) == set(statements) | {"alembic_version"}
        del statements[
            "transaction_scope"
        ]  # Private connection binding, inaccessible to the application role.
        for name, statement in statements.items():
            domain_rows, policy_rows = [], []
            for row in (await connection.execute(statement)).mappings():
                item = {k: (v.hex() if isinstance(v, bytes) else v) for k, v in row.items()}
                digest = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
                if name in {"audit_entries", "audit_heads"}:
                    policy_rows.append(digest)
                elif name == "revisions" and row["model"] in {
                    "PolicyDecision",
                    "PolicyAuditRecord",
                }:
                    policy_rows.append(digest)
                elif name == "outbox" and Event.model_validate_json(row["wire"]).type in {
                    "eaief.policy.decided.v1",
                    "eaief.audit.denied.v1",
                }:
                    policy_rows.append(digest)
                else:
                    domain_rows.append(digest)
            domain[name] = (
                len(domain_rows),
                hashlib.sha256("".join(sorted(domain_rows)).encode()).hexdigest(),
            )
            policy[name] = set(policy_rows)
        history["chain"] = await (await unit.audit()).verify()
        history["records"] = {
            a.id: a for a in await (await unit.repository(PolicyAuditRecord)).list()
        }
    return domain, policy, history


async def audit_only(world, action, *, denied=False):
    before, logs, history = await snapshot(world)
    if denied:
        with pytest.raises(PolicyDenied):
            await action()
    else:
        await action()
    after, final, recorded = await snapshot(world)
    assert before == after
    assert recorded["chain"] == history["chain"] + 1
    added = recorded["records"].keys() - history["records"].keys()
    assert len(added) == 1
    audit = recorded["records"][added.pop()]
    assert (audit.action, audit.outcome) == (
        "type.migration.preview",
        "deny" if denied else "permit",
    )
    decision, linked, _ = await world.evidence(audit.decision.id)
    assert linked == audit and decision.effect == audit.outcome
    for name, count in {"revisions": 2, "outbox": 2 if denied else 1, "audit_entries": 1}.items():
        assert logs[name] <= final[name] and len(final[name] - logs[name]) == count
    assert len(final["audit_heads"]) == len(logs["audit_heads"]) == 1


@pytest.mark.security
async def test_preview_dry_run_and_denial_write_only_the_governance_decision(world):
    registry, migration, _, _, objects = await setup_migration(world)
    refs = tuple(map(object_ref, objects))
    caller = await world.identity.create_principal(
        world.request(), world.target("other_registered", "pri"), "Registry operator"
    )
    ctx = replace(world.ctx, principal=caller.id)
    await audit_only(world, lambda: registry.preview(world.request(ctx), migration, refs[0]))
    await audit_only(world, lambda: registry.dry_run(world.request(ctx), migration, refs))
    with pytest.raises(PolicyDenied):
        await registry.apply(world.request(ctx), migration, refs)
    with pytest.raises(PolicyDenied):
        await registry.register(world.request(ctx), key(world, "blocked"), schema({}))
    with pytest.raises(PolicyDenied):
        await registry.register_migration(
            world.request(ctx),
            key(world, SOURCE_DOCUMENT),
            key(world, "indexed-document"),
            mapping(),
        )
    # The same principal now has apply only. A denied preview leaves all domain bytes intact.
    await world.install(permit("admin.type.migration.apply"))
    await audit_only(
        world, lambda: registry.preview(world.request(ctx), migration, refs[0]), denied=True
    )
    assert (await registry.apply(world.request(ctx), migration, refs))[0].revision == refs[
        0
    ].revision + 1


@pytest.mark.resilience
async def test_apply_resumes_after_a_committed_item_without_duplicate_revisions(world, monkeypatch):
    registry, migration, intake, source, objects = await setup_migration(world)
    refs = tuple(map(object_ref, objects))
    expected = await registry.dry_run(world.request(), migration, refs)
    assert expected[0].content.unpack() == {"format": "text/plain", "series": 12}
    apply_one = registry._apply_one

    async def interrupt(ctx, decision, lease, ref, prepared):
        if ref == refs[1]:
            raise asyncio.CancelledError()
        return await apply_one(ctx, decision, lease, ref, prepared)

    request = world.request()
    with monkeypatch.context() as patch:
        patch.setattr(registry, "_apply_one", interrupt)
        with pytest.raises(asyncio.CancelledError):
            await registry.apply(request, migration, refs)
    assert [len(h) for h in (await rows(world))[0].values()] == [2, 1]
    fresh = TypeRegistry(world.service)
    result = await fresh.apply(request, migration, refs)
    assert await fresh.apply(world.request(), migration, refs) == result
    with pytest.raises(StorageConflict, match="different migration"):
        await fresh.apply(request, migration, (refs[1],))
    histories, _, events = await rows(world)
    assert len(events) == 4
    for ref, original, preview in zip(result, objects, expected, strict=True):
        obj = await intake.read(world.request(), source, original.provenance.locator)
        assert object_ref(obj) == ref and obj.payload == preview
        assert obj.provenance == original.provenance and obj.id == original.id
        assert [o.revision for o in histories[obj.provenance.locator]] == [1, 2]
    # A later withdrawal of a migrated object must still decode its registered custom payload.
    target = await intake.sources.configure(
        world.request(), source, JsonObject({"records": {"b.txt": "Second."}}), {}
    )
    await intake.run(world.request(), target)
    assert (await rows(world))[0]["a.txt"][-1].lifecycle_status == "revoked"


@pytest.mark.security
async def test_registration_rejects_bad_plans_foreign_types_and_oversized_definitions(world):
    await world.install(permit("type.read"))
    registry = TypeRegistry(world.service)
    old, new = key(world, "before"), key(world, "after")
    first, last = schema({"n": "number"}), schema({"n": "integer"})
    await registry.register(world.request(), old, first)
    await registry.register(world.request(), new, last)
    for plan in (
        mapping({"op": "import", "module": "math"}),
        mapping({"op": "drop", "field": "../acl"}),
        mapping({"op": "cast", "field": "n", "to": "integer"}),
    ):
        with pytest.raises(InvalidValue):
            await registry.register_migration(world.request(), old, new, plan)
    good = mapping({"op": "constant", "field": "n", "value": 2})
    other_tenant = world.service.ids.new("ten")
    foreign = TypeKey(tenant=other_tenant, name=new.name, version=new.version)
    other = replace(world.request(), tenant=other_tenant, principal=world.service.ids.new("pri"))
    await world.identity.bootstrap(
        other, "Other workshop", "Other registrar", registration=generate_key().registration
    )
    assert (await registry.register(world.request(other), foreign, first)).definition == first
    with pytest.raises(PolicyDenied):
        await registry.read(world.request(), foreign)
    with pytest.raises(PolicyDenied):
        await registry.register_migration(world.request(), old, foreign, good)
    assert not await stored(world, "type_migrations")
    assert await registry.register_migration(world.request(), old, new, good)
    deep = {}
    for _ in range(35):
        deep = {"properties": {"a": deep}}
    for bad in (deep, {"description": "x" * 65537}):
        with pytest.raises(InvalidValue, match="limit"):
            await registry.register(
                world.request(), key(world, "oversize"), Definition(payload_schema=JsonObject(bad))
            )
    assert (await registry.register(world.request(), key(world, "bounded"), last)).revision == 1


@st.composite
def migrations(draw):
    name = draw(st.sampled_from(["count", "reading", "value"]))
    number = draw(st.integers(min_value=-10000, max_value=10000))
    cast_to = draw(st.sampled_from(["number", "string"]))
    label = draw(st.text(alphabet="abc 012", max_size=9))
    extra = draw(st.booleans())
    operation = draw(st.sampled_from(["default", "constant"]))
    return name, number, cast_to, label, extra, operation


@pytest.fixture
def object_template():
    from tests.unit.test_revision_digest import example_json

    return example_json(InformationObject)


@settings(
    max_examples=12,
    deadline=None,
    derandomize=True,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(case=migrations())
async def test_preview_equals_persisted_apply_for_generated_mappings_and_payloads(
    world, case, object_template
):

    name, n, cast_to, label, extra, op = case
    registry = TypeRegistry(world.service)
    await world.install(permit("type.migration.preview"))
    suffix = world.service.ids.new("typ").split("_")[1]
    source, target = key(world, "a-" + suffix), key(world, "b-" + suffix)
    before = schema({"n": "integer", "label": "string", "unused": "boolean"})
    after = schema({name: cast_to, "label": "string"}, [name, "label"])
    await registry.register(world.request(), source, before)
    await registry.register(world.request(), target, after)
    plan = mapping(
        {"op": "rename", "from": "n", "to": name},
        {"op": "cast", "field": name, "to": cast_to},
        {"op": "drop", "field": "unused"},
        {"op": op, "field": "label", "value": label},
    )
    ref = await registry.register_migration(world.request(), source, target, plan)
    raw = json.loads(object_template)
    raw["lifecycle_status"] = "raw"
    raw.update(id=world.service.ids.new("obj"), tenant=world.ctx.tenant, revision=1)
    for part in ("source", "snapshot", "access_decision"):
        raw["provenance"][part]["tenant"] = world.ctx.tenant
    raw["payload"] = {
        "type_id": source.name,
        "type_revision": 1,
        "content": {"n": n, "unused": True} | ({"label": "old"} if extra else {}),
    }
    raw.pop("digest", None)
    async with transaction(world.database.store, world.ctx) as unit:
        defs = await (await unit.repository(TypeDefinition)).list()
        original = InformationObject.model_validate_json(
            json.dumps(raw),
            context=PayloadRegistry(next(d for d in defs if d.type_id == source.name)),
        )
        await (await unit.repository(InformationObject)).append(original, 0)
    selected = object_ref(original)
    preview = await registry.preview(world.request(), ref, selected)
    assert preview.content.unpack() == {
        name: str(n) if cast_to == "string" else n,
        "label": "old" if extra and op == "default" else label,
    }
    (new_ref,) = await registry.apply(world.request(), ref, (selected,))
    async with transaction(world.database.store, world.ctx, False) as unit:
        applied = await (await unit.repository(InformationObject)).get(new_ref)
    assert applied.payload == preview and applied.provenance == original.provenance


@pytest.mark.resilience
async def test_expired_apply_cannot_publish_after_its_successor(world, monkeypatch):
    from datetime import timedelta

    registry, migration, _, _, objects = await setup_migration(world)
    refs = tuple(map(object_ref, objects))
    expected = await registry.dry_run(world.request(), migration, refs)
    previous = registry._apply_one
    successor = TypeRegistry(world.service)

    async def interrupt(ctx, decision, lease, ref, prepared):
        with pytest.raises(StorageConflict, match="leased"):
            await successor.apply(world.request(), migration, refs)
        world.database.clock.advance(timedelta(seconds=301))
        await successor.apply(world.request(), migration, refs)
        return await previous(ctx, decision, lease, ref, prepared)

    monkeypatch.setattr(registry, "_apply_one", interrupt)
    with pytest.raises(StorageConflict, match=r"lease|fence"):
        await registry.apply(world.request(), migration, refs)
    histories, _, notices = await rows(world)
    assert len(notices) == 4
    for obj, preview in zip(objects, expected, strict=True):
        original, migrated = histories[obj.provenance.locator]
        assert original == obj and migrated.payload == preview


@pytest.mark.security
async def test_preview_and_apply_refuse_withheld_history_and_allow_supported_sibling(world):
    registry, migration, intake, source, objects = await setup_migration(world)
    target = await intake.sources.configure(
        world.request(),
        source,
        JsonObject(
            {
                "records": {"a.txt": "Oversized measurement", "b.txt": "Second."},
                "ingestion": {"raw_bytes": 8},
            }
        ),
        {},
    )
    await intake.run(world.request(), target)
    a, b = map(object_ref, objects)
    with pytest.raises(StorageConflict):
        await registry.preview(world.request(), migration, a)
    with pytest.raises(StorageConflict):
        await registry.apply(world.request(), migration, (a,))
    # The newly withdrawn revision is itself ineligible too.
    revoked = object_ref((await rows(world))[0]["a.txt"][-1])
    with pytest.raises(StorageConflict):
        await registry.preview(world.request(), migration, revoked)
    preview = await registry.preview(world.request(), migration, b)
    (applied,) = await registry.apply(world.request(), migration, (b,))
    assert (
        await intake.read(world.request(), target, "b.txt")
    ).payload == preview and applied.revision == 2
