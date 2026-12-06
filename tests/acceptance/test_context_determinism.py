"""Rebuild the same fixed gate inputs across stores, independently of witness enumeration."""

import copy
import random
from dataclasses import asdict
from datetime import timedelta

import pytest
from sqlalchemy.engine import URL

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import ControllableClock
from eaief.model import ContextPackage, GatePublication, SufficiencyReport
from eaief.model.context_address import content_address
from eaief.ports import transaction
from eaief.services.requirements.publication import publish_gate
from eaief.services.requirements.store import reference
from tests.acceptance.test_context_projection import command, service
from tests.catalog.examples import finding
from tests.oracles.context import package_digest
from tests.policy.examples import make_world
from tests.requirements.examples import gate, register, requirement, source, spec, workshop
from tests.storage.fixtures import Database, copy_empty_sqlite

pytestmark = [
    pytest.mark.acceptance,
    pytest.mark.anyio,
    pytest.mark.ac("AC-08"),
    pytest.mark.postgres,
]


async def from_stored_report(database, monkeypatch, reverse):
    # Frozen independent id streams preserve all logical input addresses across the two stores.
    monkeypatch.setattr("eaief.kernel.ids.randbits", random.Random(11315).getrandbits)
    w = await make_world(database)
    catalog, gates = await workshop(w)
    contexts, adapter = await service(w, gates)
    task = w.target("task", "tsk")
    s = spec(w, constraints=("Preserve the two subjects.",))
    members = (requirement(w), requirement(w, predicate="observation"))
    await register(w, gates, task, s, members)
    await source(catalog, {"a": finding(s.subjects, "Passed")}, s.subjects)
    await source(
        catalog,
        {"b": finding(s.subjects, "Checked") | {"predicate": "observation"}},
        s.subjects,
        "observation",
    )
    at = catalog.later()
    cmd = gate(w, task)
    evaluated = await gates.evaluate(w.request(), cmd, as_of=at, known_at=at)
    assert evaluated.decision == "ready" and len(evaluated.evidence) == 2
    # A producer may enumerate equivalent observations in either order. Publish that actual
    # wire record and its pointer in storage. The projection gets only the ordinary command.
    fields = evaluated.model_dump(mode="json", exclude={"digest"})
    fields["id"] = w.service.ids.new("suf")
    if reverse:
        fields["evidence"].reverse()
        fields["assessments"].reverse()
    report = SufficiencyReport.model_validate_json(canonical_json(fields))
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.repository(SufficiencyReport)).append(report, 0)
        await publish_gate(
            unit,
            task,
            cmd.stage,
            GatePublication(
                report=reference(report),
                specification=reference(s),
                as_of=at,
                known_at=at,
                condition_details=(),
            ),
        )
    build = command(w, task, cmd.stage, adapter)
    ctx = w.request()
    first = await contexts.project(ctx, build)
    w.database.clock.advance(timedelta(minutes=1))
    assert await contexts.project(ctx, build) == first
    assert await contexts.project(w.request(), command(w, task, cmd.stage, adapter)) == first
    return first, tuple(r.id for r in report.evidence)


def changed(package, path, value):
    tree = copy.deepcopy(package.model_dump(mode="json", exclude={"digest", "content_digest"}))
    target = tree
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return ContextPackage.model_validate_json(canonical_json(tree))


def one_field_changes(p):
    e = p.items[0]
    ref = asdict(e.evidence)
    changes = [
        (("tenant",), "Another tenant"),
        (("task", "revision"), 2),
        (("stage",), "Review"),
        (("destination", "revision"), 2),
        (("egress_resource", "revision"), 2),
        (("sufficiency_report", "revision"), 2),
        (("policy_revision",), "Different policy"),
        (("output_schema",), {"type": "object", "required": ["count"]}),
        (("items", 0, "evidence", "revision"), 2),
        (("items", 0, "object_ref", "revision"), 2),
        (("items", 0, "locator"), "json:/another"),
        (("items", 0, "citation"), "Different citation"),
        (("items", 0, "text"), "Different text"),
        (("items", 0, "kind"), "conflict"),
        (("items", 0, "standing"), ["draft"]),
        (("items", 0, "pinned"), False),
        (("items", 0, "untrusted"), False),
        (("items", 0, "classification"), "restricted"),
        (("items", 0, "compression"), ["prefix"]),
        (("items", 0, "subjects"), ["South", "North"]),
        (("items", 0, "predicate"), "Distinct observation"),
        (("items", 0, "authority", "domain"), "Different panel"),
        (("items", 0, "tokens"), {"basis": "actual", "count": 13}),
        (("items",), [i.model_dump(mode="json") for i in reversed(p.items)]),
        (("omissions",), [{"evidence": ref, "reason": "budget"}]),
        (("strategies", 0, "name"), "Another order"),
        (("strategies", 0, "version"), "2"),
        (("strategies", 0, "settings"), {"reverse": True}),
        (("strategies", 1, "version"), "2"),
        (("render_format", "name"), "Other format"),
        (("render_format", "version"), "2"),
        (("budget", "maximum"), 9000),
        (("tokenizer", "name"), "Different counter"),
        (("tokenizer", "version"), "2"),
        (("tokens", "count"), p.tokens.count + 1),
        (("classification",), "restricted"),
        (("specification_origin",), "model"),
        (("model_name",), "Other model"),
        (("purpose",), "Different purpose"),
        (("as_of",), (p.as_of + timedelta(seconds=1)).isoformat()),
        (("known_at",), (p.known_at + timedelta(seconds=1)).isoformat()),
    ]
    for path, value in changes:
        candidate = changed(p, path, value)
        assert content_address(candidate) == package_digest(candidate) != p.content_digest, path
    for field, value in (
        ("created_at", (p.created_at + timedelta(days=1)).isoformat()),
        ("created_by", "Later reader"),
        ("revision", p.revision + 1),
    ):
        assert content_address(changed(p, (field,), value)) == p.content_digest


@pytest.mark.case("cross-store-shuffled-published-inputs")
async def test_cross_store_shuffled_determinism(
    pg_database, migrated_sqlite, tmp_path, monkeypatch
):
    path = tmp_path / "context.sqlite"
    copy_empty_sqlite(await migrated_sqlite(), path)
    clock = ControllableClock(pg_database.clock.now())
    engine = database_engine(URL.create("sqlite", database=str(path)))
    db = Database("sqlite", SQLStore(engine, clock), engine, clock, path)
    try:
        a, forward = await from_stored_report(db, monkeypatch, False)
        b, backward = await from_stored_report(pg_database, monkeypatch, True)
        assert len(forward) == 2 and forward == tuple(reversed(backward))
        assert a.content_digest == package_digest(a) == b.content_digest == package_digest(b)
        one_field_changes(a)
        print(f"SQLite/PostgreSQL reversed report witnesses: {a.content_digest}")
    finally:
        await engine.dispose()
