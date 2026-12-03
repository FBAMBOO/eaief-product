"""Registry authority, stored disclosure controls and policy checks at governed entry points."""

from dataclasses import asdict, replace
from time import perf_counter

import pytest

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue, PolicyDenied
from eaief.model import JsonObject
from eaief.ports.source_manifest import ManifestEntry
from eaief.services.catalog import Binding
from eaief.services.policy.bundles import DEFAULT_ADMIN_ROLE
from tests.catalog.examples import Workshop, builtin_binding, finding, witnesses
from tests.policy.examples import permit

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_named_predecessor_closes_only_that_exact_claim_and_never_revives(world):
    w = await Workshop(world).install()
    base = world.database.clock.now()
    fields = Binding.model_validate_json(
        canonical_json(
            w.binding.model_dump(mode="json") | {"predecessor": "previous", "valid_from": "start"}
        )
    )

    def row(value, **extra):
        return finding(value=value) | {"start": base.isoformat()} | extra

    primary = await w.source(
        {"a": row(1), "sibling": row(1)}, ["kiln"], "inspection", binding=fields
    )
    await w.ingest(primary)
    await w.derive(primary)
    before = await w.resolve("kiln", "inspection", base, base)
    refs = {e.locator: r for e, r in await witnesses(world)}
    corrected = w.later()
    replacement = row(2, previous=asdict(refs["a.json"]))
    other = await w.source({"correction": replacement}, ["kiln"], "inspection", binding=fields)
    await w.ingest(other)
    await w.derive(other)
    change = await w.resolve("kiln", "inspection", base, corrected)
    assert before.kind == "fact" and set(before.witnesses) == set(refs.values())
    assert change.kind == "conflict" and len(change.witnesses) == 2
    assert refs["sibling.json"] in change.witnesses and refs["a.json"] not in change.witnesses
    assert await w.resolve("kiln", "inspection", base, base) == before
    w.later()
    hostile = await w.source(
        {"attempt": row(99, previous=asdict(refs["sibling.json"]))},
        [],
        "inspection",
        binding=fields,
    )
    await w.ingest(hostile)
    with pytest.raises(InvalidValue):
        await w.derive(hostile)
    assert await w.resolve("kiln", "inspection", base, world.database.clock.now()) == change
    end = w.later()
    other = await w.sources.configure(
        world.request(), other, w.configuration({"correction": row(2, status="withdrawn")}), {}
    )
    await w.ingest(other)
    await w.derive(other)
    after = await w.resolve("kiln", "inspection", base, end)
    assert (after.value, after.witnesses) == (1, (refs["sibling.json"],))


async def test_enabled_roles_unknown_classification_and_decision_witnesses(world, monkeypatch):
    w = await Workshop(world).install()
    base = world.database.clock.now()
    await world.identity.set_role(world.request(), world.tenant, "inspectors", True)
    viewer = world.target("other_registered", "pri")
    await world.identity.create_principal(
        world.request(), viewer, "Inspector", roles=("inspectors",)
    )
    await world.identity.assign_roles(
        world.request(), world.admin, (DEFAULT_ADMIN_ROLE, "inspectors")
    )
    real = ManifestEntry.document

    def attributed(entry):
        raw = real(entry).unpack()
        raw["metadata"]["classification"] = "public"
        if entry.locator == "private.json":
            raw["metadata"]["acl"] = ["inspectors"]
        if entry.locator == "internal.json":
            raw["metadata"]["classification"] = "internal"
        return JsonObject(raw)

    monkeypatch.setattr(ManifestEntry, "document", attributed)
    ref = await w.source(
        {
            "public": finding(value=1),
            "private": finding(value=2),
            "internal": finding(("annex",), value=3),
        },
        ["kiln", "annex"],
        "inspection",
        ceiling="internal",
    )
    await w.ingest(ref)
    await w.derive(ref)
    refs = {e.locator: r for e, r in await witnesses(world)}
    conflict = await w.resolve("kiln", "inspection", base, base)
    assert conflict.kind == "conflict"
    assert (
        await w.catalogue.resolve(
            replace(world.request(), principal=viewer.id), "kiln", "inspection", base, base
        )
    ) == conflict
    now = w.later()
    await w.catalogue.resolve_conflict(
        world.request(), conflict.conflict, refs["public.json"], base, None
    )
    assert (await w.resolve("kiln", "inspection", base, now)).value == 1
    await world.identity.set_role(world.request(), world.tenant, "inspectors", False)
    forged = replace(
        world.request(),
        principal=viewer.id,
        roles=frozenset({"inspectors"}),
        attributes={"clearance": "restricted"},
    )
    limited = await w.catalogue.resolve(forged, "kiln", "inspection", base, now)
    assert (limited.reason, limited.witnesses) == ("restricted", (refs["public.json"],))
    assert refs["private.json"].id not in limited.model_dump_json()
    await world.install(
        permit("*"),
        lattice={"default": "public", "levels": {"public": [], "restricted": ["public"]}},
    )
    assert (
        await w.catalogue.resolve(forged, "annex", "inspection", base, now)
    ).reason == "restricted"
    await world.identity.set_role(world.request(), world.tenant, "inspectors", True)
    assert (
        await w.catalogue.resolve(
            replace(world.request(), principal=viewer.id), "kiln", "inspection", base, now
        )
    ).value == 1
    for action in (
        lambda: w.catalogue.register_rule(forged, ref),
        lambda: w.catalogue.propose_equivalence(forged, "a", "b", 1.0, refs["public.json"]),
        lambda: w.catalogue.decide_equivalence(forged, refs["public.json"], "same", base),
        lambda: w.catalogue.resolve_conflict(
            forged, conflict.conflict, refs["public.json"], base, None
        ),
        lambda: w.catalogue.import_semantic_model(forged, ref, "model.json"),
    ):
        with pytest.raises(PolicyDenied):
            await action()


async def test_equality_changes_only_with_governing_definition(world):
    w = await Workshop(world).install()
    base = world.database.clock.now()
    source = await w.source(
        {"a": finding(value="Valve"), "b": finding(value="VALVE")}, ["kiln"], "inspection"
    )
    await w.ingest(source)
    await w.derive(source)
    assert (await w.resolve("kiln", "inspection", base, base)).kind == "conflict"
    when = w.later()
    spec = builtin_binding(world.ctx.tenant, "definition")
    row = {
        "subjects": ["inspection"],
        "predicate": "definition",
        "status": "final",
        "valid_from": base.isoformat(),
        "conclusion": {"terms": ["inspection"], "comparison": {"mode": "casefold"}},
    }
    rules = await w.source({"rules": [row]}, ["inspection"], "definition", binding=spec)
    await w.ingest(rules)
    await w.catalogue.derive(world.request(), rules, spec.type_key)
    same = await w.resolve("kiln", "inspection", base, when)
    assert same.kind == "fact" and len(same.witnesses) == 3 and same.value == "VALVE"
    assert (await w.resolve("kiln", "inspection", base, base)).kind == "conflict"


async def test_derivation_throughput_counts_observations(world):
    w = await Workshop(world).install()
    count = 32
    rows = [finding((f"line-{i}",), value=i) for i in range(count)]
    fields = Binding.model_validate_json(
        canonical_json(w.binding.model_dump(mode="json") | {"input": "json_array"})
    )
    ref = await w.source(
        {"observations": rows}, [r["subjects"][0] for r in rows], "inspection", binding=fields
    )
    await w.ingest(ref)
    started = perf_counter()
    assert await w.derive(ref) == 1
    elapsed = perf_counter() - started
    assert len(await witnesses(world)) == count
    print(
        f"{world.database.name} derived {count} records in {elapsed:.3f}s ({count / elapsed:.1f} records/s)"
    )


async def test_proposal_never_links_a_pair_and_private_identity_cannot_leak(world, monkeypatch):
    w = await Workshop(world).install()
    base = world.database.clock.now()
    meta = ManifestEntry.document

    def metadata(entry):
        doc = meta(entry).unpack()
        if entry.locator == "named.json":
            doc["metadata"]["acl"] = [world.ctx.principal]
        return JsonObject(doc)

    monkeypatch.setattr(ManifestEntry, "document", metadata)
    ordinary = world.target("other_registered", "pri")
    await world.identity.create_principal(world.request(), ordinary, "Reader")
    predicate = "inspection"
    a, b, alias = "engine-A", "engine-B", "engine-X"
    c = "engine-C"
    evidence = await w.source(
        {"found": finding((a, b), "approved"), "draft": finding((a, c), "review", "draft")},
        [a, b, c],
        predicate,
    )
    await w.ingest(evidence)
    await w.derive(evidence)
    now = w.later()
    edge = builtin_binding(world.ctx.tenant, "equivalence")
    doc = {
        "subjects": [alias, b],
        "predicate": "equivalence",
        "conclusion": "same",
        "status": "final",
        "valid_from": base.isoformat(),
    }
    source = await w.source({"named": [doc]}, [alias, b], "equivalence", binding=edge)
    await w.ingest(source)
    await w.catalogue.derive(world.request(), source, edge.type_key)
    obs = {e.locator: ref for e, ref in await witnesses(world)}
    await w.catalogue.propose_equivalence(world.request(), alias, b, 1.0, obs["named.json#/0"])
    proposed = w.later()
    assert (await w.resolve((a, alias), predicate, base, proposed)).reason == "no_record"
    assert (await w.resolve((alias, b), "equivalence", base, proposed)).reason == "no_record"
    assert (await w.resolve((a, b), predicate, base, proposed)).value == "approved"
    await w.catalogue.decide_equivalence(world.request(), obs["named.json#/0"], "same", base)
    governed = w.later()
    linked = await w.resolve((a, alias), predicate, base, governed)
    assert linked.value == "approved" and set(linked.witnesses) == {
        obs["found.json"],
        obs["named.json#/0"],
    }
    assert (await w.resolve((a, c), predicate, base, governed)).reason == "not_final"
    assert (await w.resolve((a, alias), predicate, base, now)).reason == "no_record"
    restricted = await w.catalogue.resolve(
        replace(world.request(), principal=ordinary.id), (a, alias), predicate, base, governed
    )
    assert (restricted.reason, restricted.witnesses) == ("restricted", (obs["found.json"],))
    assert obs["named.json#/0"].id not in restricted.model_dump_json()


async def test_history_can_report_a_conflict_without_a_materialized_object(world, monkeypatch):
    from eaief.services.catalog import conflicts

    w = await Workshop(world).install()
    ref = await w.source({"one": finding(value=1), "two": finding(value=2)}, ["kiln"], "inspection")
    await w.ingest(ref)

    async def absent(*args):
        pass

    with monkeypatch.context() as patch:
        patch.setattr(conflicts, "open_conflict", absent)
        await w.derive(ref)
    now = world.database.clock.now()
    conflict = await w.resolve("kiln", "inspection", now, now)
    assert (
        conflict.kind == "conflict" and conflict.conflict is None and len(conflict.witnesses) == 2
    )
