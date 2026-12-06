"""Gate candidates and confirmed identity mappings have different selection requirements."""

from dataclasses import replace

import pytest

from eaief.kernel.canonical import digest
from eaief.model import AuthorityScope, EvidenceRule, JsonObject, SufficiencyReport
from eaief.model.information import LifecycleStatus
from eaief.model.tasks import EvidenceSelector
from eaief.ports import transaction
from eaief.ports.catalogue_storage import catalogue_data
from eaief.ports.source_manifest import ManifestEntry
from eaief.services.requirements.store import reference
from tests.catalog.examples import builtin_binding
from tests.integration.test_requirement_evidence import declared
from tests.oracles.entity_candidates import (
    ENTITY_CASES,
    ENTITY_RULE_CASES,
    INVISIBLE_MAPPING,
    MIXED_MAPPING,
)
from tests.requirements.examples import gate, reasons, register, requirement, revise, spec, workshop

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-05"),
    pytest.mark.case("T-AC05-N"),
]


async def entity(
    w,
    catalog,
    name,
    key,
    status="final",
    source_matches=True,
    locator="record",
    valid_from=None,
    *,
    source_predicate="entity",
    domain="Workshop",
):
    binding = builtin_binding(w.ctx.tenant, "entity")
    row = dict(
        subjects=[name],
        predicate="entity",
        status=status,
        valid_from=(valid_from or w.database.clock.now()).isoformat(),
        conclusion=dict(namespace="rail", local_key=key, display_name=name),
    )
    src = await catalog.source(
        {locator: [row]},
        (name if source_matches else "Other district",),
        source_predicate,
        binding=binding,
        domain=domain,
    )
    await catalog.ingest(src)
    await catalog.catalogue.derive(w.request(), src, binding.type_key)
    catalog.later()
    return src


async def entity_task(w, service, name, key, rule_scope, kind):
    scope = ("South station" if rule_scope == "other_subject" else name,)
    member = declared(w, "eaief.entity", "entity", ("station",), scope, entity_mapping=True)
    if rule_scope == "other_domain":
        rule = member.evidence_rule.model_dump(mode="json")
        rule["authority"]["domain"] = "Independent board"
        member = revise(member, evidence_rule=rule)
    task = w.target("task", "tsk")
    await register(w, service, task, spec(w, kind, fields=JsonObject({"station": key})), (member,))
    return gate(w, task)


async def stored(w, service, command):
    value = await service.evaluate(w.request(), command)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        return await (await unit.repository(SufficiencyReport)).get(reference(value))


async def keys(w, key, at):
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        data = await catalogue_data(unit)
        return [
            tuple(
                item.unpack()["witness"]["id"] for item in await data.entries(kind, digest(key), at)
            )
            for kind in ("gate-entity-candidate", "entity")
        ]


async def test_six_entity_key_cases(world):
    w = world
    catalog, service = await workshop(w)
    for i, (status, covers, scope, raw_count, reason, count) in enumerate(ENTITY_CASES):
        name, key = f"North station {i}", f"station-{i}"
        if status:
            await entity(w, catalog, name, key, status, covers)
        command = await entity_task(w, service, name, key, scope, f"Identify station {i}")
        candidates, authoritative = await keys(w, key, catalog.later())
        row = await stored(w, service, command)
        gaps = await reasons(w, row)
        print(
            f"entity backend={w.database.name} case={i + 1} candidates={len(candidates)} identity={len(authoritative)} decision={row.decision} gaps={gaps} witnesses={len(row.evidence)}"
        )
        assert len(candidates) == raw_count
        assert len(authoritative) == int(status == "final" and covers)
        assert (row.decision, gaps, len(row.evidence)) == (
            "blocked" if reason else "ready",
            (reason,) if reason else (),
            count,
        )


@pytest.mark.parametrize("scenario", ENTITY_RULE_CASES)
async def test_entity_authority_without_selector_status(world, scenario):
    w = world
    case = ENTITY_RULE_CASES[scenario]
    catalog, service = await workshop(w)
    name, key = "North station", "station-17"
    await entity(w, catalog, name, key, case.record_status, source_predicate=case.source_predicate)
    member = requirement(
        w,
        selector=EvidenceSelector(
            channel="catalogue",
            type_id="eaief.entity",
            type_revision=1,
            subject_fields=("station",),
            predicate="entity",
            entity_mapping=True,
        ),
        rule=EvidenceRule(
            authority=AuthorityScope(
                domain="Workshop", subjects=(case.rule_subject,), predicates=(case.rule_predicate,)
            ),
            minimum_status=LifecycleStatus(case.minimum_status),
            independent_sources=1,
        ),
    )
    task = w.target("task", "tsk")
    await register(w, service, task, spec(w, fields=JsonObject({"station": key})), (member,))
    candidates, _ = await keys(w, key, catalog.later())
    print(f"raw {w.database.name} {scenario}: candidates={candidates}")
    assert len(candidates) == case.candidates

    report = await stored(w, service, gate(w, task))
    gaps = await reasons(w, report)
    witnesses = tuple(ref.id for ref in report.evidence)
    print(
        f"stored {w.database.name} {scenario}: {report.decision} gaps={gaps} witnesses={witnesses}"
    )
    assert (report.decision, gaps, len(witnesses)) == (case.decision, case.gaps, case.witnesses)
    assert witnesses == (candidates if case.witnesses else ())
    assert report.assessments[0].evidence == report.evidence


async def test_unqualified_mappings_contribute_no_identity_and_no_conflict(world):
    w = world
    catalog, service = await workshop(w)
    a, key = "North station", "station-17"
    await entity(w, catalog, a, key)
    cmd = await entity_task(w, service, a, key, "matching", "Identify station")
    now = catalog.later()
    before = await catalog.resolve((key, a), "equivalence", now, now)
    assert before.kind == "fact" and before.value == "same" and len(before.witnesses) == 1
    supported = await stored(w, service, cmd)
    await entity(w, catalog, "Eastern annex", key, "draft")
    await entity(w, catalog, "Western annex", key, "final", False)
    now = catalog.later()
    raw, confirmed = await keys(w, key, now)
    assert len(raw) == 3 and len(confirmed) == 1
    for name in ("Eastern annex", "Western annex"):
        unmapped = await catalog.resolve((key, name), "equivalence", now, now)
        assert unmapped.kind == "unknown" and unmapped.reason == "no_record"
        assert all(ref.id in confirmed for ref in unmapped.witnesses)
    assert (await catalog.resolve((key, a), "equivalence", now, now)) == before
    mixed = await stored(w, service, cmd)
    assert (mixed.decision, await reasons(w, mixed), len(mixed.evidence)) == MIXED_MAPPING
    assert mixed.evidence == supported.evidence


async def test_unreadable_entity_draft_equals_absence(world, monkeypatch):
    w = world
    catalog, service = await workshop(w)
    a, key = "North station", "station-17"
    cmd = await entity_task(w, service, a, key, "matching", "Identify station")
    absent = await stored(w, service, cmd)
    viewer = w.target(prefix="pri")
    await w.identity.create_principal(w.request(), viewer, "Register custodian", ())
    document = ManifestEntry.document

    def acl(entry):
        fields = document(entry).unpack()
        if entry.locator == "restricted.json":
            fields["metadata"]["acl"] = [viewer.id]
        return JsonObject(fields)

    monkeypatch.setattr(ManifestEntry, "document", acl)
    await entity(w, catalog, a, key, "draft", locator="restricted")
    assert len((await keys(w, key, catalog.later()))[0]) == 1
    hidden = await stored(w, service, cmd)
    assert hidden.digest == absent.digest and hidden.assessments == absent.assessments
    assert (hidden.decision, await reasons(w, hidden), len(hidden.evidence)) == INVISIBLE_MAPPING
    visible = await service.evaluate(
        replace(w.request(), principal=viewer.id), revise(cmd, created_by=viewer.id)
    )
    assert await reasons(w, visible) == ("unverified",)
