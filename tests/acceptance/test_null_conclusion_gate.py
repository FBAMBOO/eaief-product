"""Compare generated JSON conclusions with actual witnesses and projected package items."""

import json
import random

import pytest

from eaief.model import ContextPackage
from tests.acceptance.test_context_projection import command, service
from tests.catalog.examples import finding, witnesses
from tests.requirements.examples import gate, reasons, register, requirement, source, spec, workshop


def conclusions():
    """Construct labelled conclusions independently of the gate and segment parser."""
    yield {"a": None}, False
    yield [None], False
    yield "null", True
    rng = random.Random(12911)
    for leaf, supported in [(None, False), (" \t", False), (False, True), (0, True), (" X ", True)]:
        value = leaf
        for _ in range(rng.randint(1, 4)):
            sibling = rng.choice([None, "", "  "])
            value = [sibling, value] if rng.randrange(2) else {"nested": value, "other": sibling}
        yield value, supported


@pytest.mark.anyio
@pytest.mark.acceptance
@pytest.mark.ac("AC-19")
@pytest.mark.case("generated-null-and-valued-leaves")
async def test_every_admitted_conclusion_builds_at_least_one_item(world):
    catalogue, gates = await workshop(world)
    projection, adapter = await service(world, gates)
    task = world.target("task", "tsk")
    specification = spec(world)
    pair = specification.subjects
    values = {f"inspection-{i}": case for i, case in enumerate(conclusions())}
    members = tuple(requirement(world, predicate=key, priority="optional") for key in values)
    await register(world, gates, task, specification, members)
    records = {key: finding(pair, value) | {"predicate": key} for key, (value, _) in values.items()}
    await source(catalogue, records, pair, tuple(values))
    catalogue.later()
    g = gate(world, task)
    report = await gates.evaluate(world.request(), g)
    package = await projection.project(world.request(), command(world, task, g.stage, adapter))
    assert isinstance(package, ContextPackage)
    rows = {row.predicate: (json.loads(row.conclusion), ref) for row, ref in await witnesses(world)}
    assert set(rows) == set(values)
    for key, (value, supported) in values.items():
        original, ref = rows[key]
        assert original == value
        items = [item for item in package.items if item.evidence == ref]
        assert (ref in report.evidence) == bool(items)
        assert (ref in report.evidence) == supported, (key, original, [item.text for item in items])
        if value == "null":
            assert [item.text for item in items] == ["null"]
    assert await reasons(world, report) == ("unverified",) * sum(
        not flag for _, flag in values.values()
    )
