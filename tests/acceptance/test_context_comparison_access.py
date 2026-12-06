"""Read each stored disposition through the same present-access boundary."""

from dataclasses import asdict, replace

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.errors import StorageIntegrity
from eaief.model import Evidence, JsonObject
from eaief.model.context_address import content_address, context_ref
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.services.context.differences import record_versions
from eaief.services.context.invalidation import index_dependencies
from tests.acceptance.test_context_lifecycle import build_s1
from tests.requirements.examples import reference, revise

pytestmark = [pytest.mark.anyio, pytest.mark.acceptance, pytest.mark.ac("AC-08")]


async def append_version(w, unit, case, previous, items):
    package = revise(
        previous,
        revision=previous.revision + 1,
        predecessor=asdict(context_ref(previous)),
        items=[item.model_dump(mode="json") for item in items],
    )
    package = revise(package, content_digest=content_address(package))
    await (await context_data(unit)).append(package)
    await index_dependencies(unit, package)
    ref = context_ref(package)
    await record_versions(
        unit, case.context.requirements.policy, w.ctx, ref, case.task, frozenset()
    )
    return package


async def stored_detail(unit, previous, current):
    state = await unit.security()
    link = await state.get("context-comparison", digest([asdict(previous), asdict(current)]))
    address = link.unpack()["address"]
    detail = await state.get("context-diff-details", address)
    return address, detail.unpack()


@pytest.mark.case("every-stored-disposition-has-the-same-withheld-entry")
async def test_every_comparison_class_has_one_placeholder(world, tmp_path, monkeypatch):
    w = world
    case = await build_s1(w, tmp_path, monkeypatch)
    card = next(item for item in case.package.items if item.text == case.card)
    manual = next(item for item in case.package.items if item.text == case.manual)
    async with transaction(w.database.store, w.ctx) as unit:
        repository = await unit.repository(Evidence)
        original = await repository.get(manual.evidence)
        segments = {}
        for name in ("retained", "revision", "text", "invalidated", "removed", "added"):
            witness = revise(original, id=w.service.ids.new("evd"))
            await repository.append(witness, 0)
            segments[name] = revise(manual, evidence=asdict(reference(witness)))
        previous = await append_version(
            w, unit, case, case.package, (card, *[v for k, v in segments.items() if k != "added"])
        )
        first_revision = await repository.get(segments["revision"].evidence)
        newer = revise(first_revision, revision=2)
        await repository.append(newer, 1)
    old = context_ref(previous)
    assert await case.context.invalidate(
        w.request(), segments["invalidated"].evidence, "withdrawn"
    ) == (old,)
    async with transaction(w.database.store, w.ctx) as unit:
        current = await append_version(
            w,
            unit,
            case,
            previous,
            (
                card,
                segments["retained"],
                revise(segments["revision"], evidence=asdict(reference(newer))),
                revise(
                    segments["text"],
                    text=case.manual[:4],
                    compression=("workshop-prefix@1:prefix",),
                ),
                segments["added"],
            ),
        )
        new = context_ref(current)
        _, detail = await stored_detail(unit, old, new)
    raw = detail["positions"]
    assert [(entry["kind"], entry.get("replacement_kind")) for entry in raw] == [
        ("retention", None),
        ("retention", None),
        ("replacement", "revision"),
        ("replacement", "text"),
        ("invalidation", None),
        ("removal", None),
        ("addition", None),
    ]
    entitled = await case.context.diff(w.request(), case.task, old, new)
    assert (
        JsonObject({"positions": [asdict(c) for c in entitled.changes]}).unpack()["positions"]
        == raw
    )
    await w.identity.assign_roles(w.request(), case.visitor, ())
    reader = replace(w.ctx, principal=case.visitor.id)
    limited = await case.context.diff(w.request(reader), case.task, old, new)
    assert len(limited.changes) == len(raw)
    assert [asdict(c) for c in limited.changes] == [
        raw[0],
        *[{"state": "withheld"} for _ in raw[1:]],
    ]
    for view in (limited.previous, limited.current):
        assert view.items[0].item.text == case.card
        assert all(item.state == "withheld" for item in view.items[1:])


@pytest.mark.case("stored-comparison-authenticates-its-position-details")
async def test_altered_comparison_detail_is_refused(world, tmp_path, monkeypatch):
    w = world
    case = await build_s1(w, tmp_path, monkeypatch)
    ref = context_ref(case.package)
    verified = await case.context.diff(w.request(), case.task, ref, ref)
    assert [entry.kind for entry in verified.changes] == ["retention", "retention"]
    async with transaction(w.database.store, w.ctx) as unit:
        address, original = await stored_detail(unit, ref, ref)
        altered = dict(original, positions=list(reversed(original["positions"])))
        assert digest(original) == address and digest(altered) != address
        await (await unit.security()).put("context-diff-details", address, JsonObject(altered))
    with pytest.raises(StorageIntegrity, match=r"^The stored comparison failed verification\.$"):
        await case.context.diff(w.request(), case.task, ref, ref)
    sibling = case.independent_package
    assert (
        await case.context.diff(w.request(), case.independent_task, sibling, sibling)
    ).changes == ()
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.security()).put("context-diff-details", address, JsonObject(original))
    assert (await case.context.diff(w.request(), case.task, ref, ref)).changes == verified.changes
