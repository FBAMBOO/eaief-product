"""Read each register on its own, then check how the persisted gate uses their mappings."""

from collections import Counter
from dataclasses import asdict

import pytest

from eaief.model import Gap, JsonObject
from eaief.ports import transaction
from eaief.services.catalog.witnesses import audience
from eaief.services.requirements.evidence import EvidenceSearch
from eaief.services.requirements.store import reference
from tests.catalog.examples import finding, witnesses
from tests.integration.test_entity_candidates import entity, stored
from tests.integration.test_requirement_evidence import declared
from tests.oracles.entity_resolution import MAPPINGS, RESOLUTION_CASES
from tests.requirements.examples import gate, profile, revise, source, spec, workshop

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-05", "AC-06"),
    pytest.mark.case("T-AC05-N", "T-AC06-R"),
]

STATIONS = ("North station", "South station")
LOCAL_KEY = "station-17"


async def register_evidence(w, catalog):
    for domain, station in (
        ("Rail register", "North station"),
        ("Survey register", "North station"),
        ("District register", "South station"),
    ):
        await entity(w, catalog, station, LOCAL_KEY, domain=domain)
    await source(catalog, {s: finding((s,), s) for s in STATIONS}, STATIONS)
    catalog.later()
    labels = {
        ref: row.authority.domain if row.predicate == "entity" else row.subjects[0]
        for row, ref in await witnesses(w)
    }
    assert Counter(labels.values()) == Counter(
        (*STATIONS, "Rail register", "Survey register", "District register")
    )
    return labels


def mapping(w, domain, *, priority="required", condition=None, fields=("station",)):
    member = declared(w, "eaief.entity", "entity", fields, STATIONS, entity_mapping=True)
    rule = member.evidence_rule.model_dump(mode="json")
    rule["authority"]["domain"] = domain
    return revise(member, evidence_rule=rule, priority=priority, predicate=condition)


def mapping_rules(w):
    inspection = dict(field="mode", operator="eq", operand="inspection")
    return {
        "rail": mapping(w, "Rail register"),
        "survey": mapping(w, "Survey register"),
        "district": mapping(w, "District register"),
        "optional": mapping(w, "District register", priority="optional"),
        "inactive": mapping(
            w,
            "Rail register",
            priority="conditional",
            condition=inspection | {"operand": "maintenance"},
        ),
        "active": mapping(
            w,
            "Rail register",
            priority="conditional",
            condition=dict(field="activities", operator="contains", operand="inspection"),
        ),
        "undecided": mapping(
            w,
            "Rail register",
            priority="conditional",
            condition=inspection | {"field": "unspecified_mode"},
        ),
        "two-fields": mapping(w, "Rail register", fields=("station", "second_station")),
        "no-selector": revise(mapping(w, "Rail register"), selector=None),
        "other-field": mapping(w, "Rail register", fields=("second_station",)),
    }


async def check_raw_mappings(w, catalog, task, specification, rules, dependent, labels):
    now = w.database.clock.now()
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        search = EvidenceSearch(
            unit, catalog.catalogue, w.ctx, await audience(unit, w.ctx), task, now, now, now
        )
        for name, r in rules.items():
            match = await search.match(specification, r, ())
            expected = MAPPINGS[name]
            raw = (match.entity, match.reason, tuple(labels[ref] for ref in match.evidence))
            print(f"raw {w.database.name} {name}: {raw}")
            assert raw == (
                expected.entity,
                expected.raw_reason,
                (expected.witness,) if expected.witness else (),
            )
        unmapped = await search.match(specification, dependent, ())
        assert unmapped.reason == "missing" and not unmapped.evidence


async def test_only_consistent_applicable_hard_mappings_supply_a_subject(world):
    w = world
    catalog, service = await workshop(w)
    labels = await register_evidence(w, catalog)
    task = w.target("task", "tsk")
    specification = spec(
        w,
        fields=JsonObject(
            dict(
                station=LOCAL_KEY,
                second_station=LOCAL_KEY,
                mode="inspection",
                activities=["inspection"],
            )
        ),
    )
    await service.specifications.submit(w.request(), task, specification)
    rules = mapping_rules(w)
    dependent = declared(w, "workshop.finding", "inspection", ("station",), STATIONS)
    await check_raw_mappings(w, catalog, task, specification, rules, dependent, labels)
    version = profile(w, specification, ())
    installed = set()
    observed = {}
    for revision, (label, case) in enumerate(RESOLUTION_CASES.items(), 1):
        # Put the dependent first so it cannot accidentally be answered by iteration order.
        members = (dependent, *(rules[name] for name in case.mappings))
        version = revise(
            version, revision=revision, requirements=[asdict(reference(r)) for r in members]
        )
        await service.profiles.install(
            w.request(), version, tuple(r for r in members if r.id not in installed)
        )
        installed.update(r.id for r in members)
        report = await stored(w, service, gate(w, task))
        async with transaction(w.database.store, w.ctx, write=False) as unit:
            repo = await unit.repository(Gap)
            gaps = {ref: await repo.get(ref) for ref in report.gaps}
        assert report.profile == reference(version)
        assert tuple(a.requirement for a in report.assessments) == version.requirements
        assert {a.gap for a in report.assessments if a.gap} == set(gaps)
        assert all(gaps[a.gap].requirement == a.requirement for a in report.assessments if a.gap)
        assert set(report.evidence) == {ref for a in report.assessments for ref in a.evidence}
        reading, *mappings = report.assessments
        actual_mappings = [
            (
                a.state,
                a.hard,
                tuple(labels[ref] for ref in a.evidence),
                gaps[a.gap].reason if a.gap else None,
            )
            for a in mappings
        ]
        actual = (
            report.decision,
            reading.state,
            gaps[reading.gap].reason if reading.gap else None,
            tuple(labels[ref] for ref in reading.evidence),
        )
        print(f"stored {w.database.name} {label}: mappings={actual_mappings} dependent={actual}")
        assert reading.hard
        observed[label] = actual_mappings, actual

    for label, case in RESOLUTION_CASES.items():
        expected = [MAPPINGS[name] for name in case.mappings]
        assert observed[label][0] == [
            (
                m.stored_state,
                m.hard,
                (m.witness,) if m.stored_state == "satisfied" else (),
                m.stored_gap,
            )
            for m in expected
        ], label
        assert observed[label][1] == (
            case.decision,
            "gap" if case.dependent_gap else "satisfied",
            case.dependent_gap,
            (case.reading_witness,) if case.reading_witness else (),
        ), label
