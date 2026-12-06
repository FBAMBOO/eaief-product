"""Decision precedence, current authority, gap provenance and caller-visible disclosure."""

from dataclasses import asdict, replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from eaief.adapters.storage.schema import outbox
from eaief.kernel.errors import MissingRecord
from eaief.model import Event, Gap, JsonObject, Predicate, ReportGap, SufficiencyReport
from eaief.ports import transaction
from eaief.ports.source_manifest import ManifestEntry
from eaief.services.requirements.store import reference
from tests.catalog.examples import finding, witnesses
from tests.oracles.sufficiency import expected_decision
from tests.requirements.examples import (
    gate,
    meta,
    profile,
    reasons,
    register,
    requirement,
    revise,
    source,
    spec,
    workshop,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-05", "AC-06"),
    pytest.mark.case("T-AC05-N", "T-AC06-P"),
]


async def test_gap_register_and_six_outcomes_in_priority_order(world):
    w = world
    catalog, service = await workshop(w)
    await source(catalog, {"applicable": finding(("North", "South"), True)}, ("North", "South"))
    catalog.later()
    task = w.target("task", "tsk")
    s = spec(w)
    hard = requirement(w)
    soft = requirement(w, priority="optional", predicate="authorization")
    missing = requirement(w, predicate="audit")
    false = requirement(
        w,
        priority="conditional",
        condition=Predicate(field="objective", operator="contains", operand="unrelated"),
    )
    unresolved = requirement(
        w,
        priority="conditional",
        condition=Predicate(field="inspector", operator="ne", operand="vacant"),
    )
    await service.specifications.submit(w.request(), task, s)
    command = gate(w, task)
    report = await service.evaluate(w.request(), command)
    assert report.decision == expected_decision("absent", [], [])
    p = profile(w, s, ())
    await service.profiles.install(w.request(), p)
    empty = await service.evaluate(w.request(), command)
    assert (
        empty.profile == reference(p)
        and empty.unevaluated_reason == "empty_profile"
        and empty.decision == "not_evaluated"
    )
    # Each revision has a construction-time answer key. Reports persist exact revisions.
    cases = [
        ((soft, false), [], [False], False, "not_applicable"),
        ((hard, soft, unresolved), [True], [False], True, "awaiting_input"),
        ((hard, missing), [True, False], [], False, "blocked"),
        ((soft, hard), [True], [False], False, "conditional"),
        ((hard,), [True], [], False, "ready"),
    ]
    stored = set()
    frozen = []
    for members, needed, optional, uncertain, answer in cases:
        expected = expected_decision("active", needed, optional, uncertain)
        assert expected == answer
        p = revise(p, revision=p.revision + 1, requirements=[rref(r) for r in members])
        await service.profiles.install(
            w.request(), p, tuple(r for r in members if r.id not in stored)
        )
        stored.update(r.id for r in members)
        ctx = w.request()
        report = await service.evaluate(ctx, command)
        assert (
            report.decision == expected
            and report.stage == command.stage
            and report.profile == reference(p)
        )
        assert report == await service.evaluate(ctx, command)
        assert report == await service.evaluate(w.request(), command)
        assert len({a.requirement for a in report.assessments}) == len(members)
        assert len(set(report.gaps)) == sum(a.state == "gap" for a in report.assessments)
        if uncertain:
            assert any("inspector" in text for text in report.awaited_input)
        if report.conditions:
            assert len(report.conditions) == 1 and soft.id in report.conditions[0]
        if answer == "conditional":
            assert not any(a.hard and a.gap for a in report.assessments)
            gcmd = ReportGap(
                **meta(w, "cmd"),
                idempotency_key=w.service.ids.new("req"),
                task=task,
                requirement=reference(soft),
                detail="This text cannot certify evidence.",
            )
            gctx = w.request()
            gap = await service.report_gap(gctx, gcmd, reference(report))
            assert (
                gap.reason == "missing"
                and gap.detail != gcmd.detail
                and reference(gap) in report.gaps
            )
            assert await service.report_gap(gctx, gcmd, reference(report)) == gap
        frozen.append(report)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        repo = await unit.repository(SufficiencyReport)
        for saved in frozen:
            assert await repo.get(reference(saved)) == saved
    different = await service.evaluate(w.request(), gate(w, task, "Final review"))
    assert different.stage == "Final review" and different.profile == frozen[-1].profile


def rref(row):
    from dataclasses import asdict

    return asdict(reference(row))


@pytest.mark.parametrize("scenario", ("soft", "status", "sources", "age", "authority", "model"))
async def test_soft_evidence_and_weak_rules_do_not_waive_a_hard_gap(world, scenario):
    w = world
    catalog, service = await workshop(w)
    subjects = ("North", "South")
    original_source = await source(
        catalog, {"a": finding(subjects, True), "b": finding(subjects, True)}, subjects
    )
    catalog.later()
    task = w.target("task", "tsk")
    s = spec(w, scenario)
    required = requirement(w)
    rule = required.evidence_rule
    optional = requirement(w, priority="optional")
    if scenario == "soft":
        required = requirement(w, predicate="permit")
    if scenario == "status":
        required = revise(
            required, evidence_rule=rule.model_dump(mode="json") | {"minimum_status": "verified"}
        )
    if scenario == "sources":
        required = revise(
            required, evidence_rule=rule.model_dump(mode="json") | {"independent_sources": 2}
        )
    if scenario == "age":
        required = revise(
            required, evidence_rule=rule.model_dump(mode="json") | {"max_age_seconds": 2}
        )
        w.database.clock.advance(timedelta(seconds=5))
    if scenario == "authority":
        required = requirement(w, predicate="certification")
        await source(
            catalog,
            {"unsigned": finding(subjects, True) | {"predicate": "certification"}},
            subjects[:1],
            "certification",
        )
        catalog.later()
    if scenario == "model":
        required = requirement(
            w, predicate="signed", description="The model asserts this requirement was met."
        )
    p = await register(w, service, task, s, (required, optional))
    blocked = await service.evaluate(w.request(), gate(w, task))
    expected = {
        "sources": "unverified",
        "status": "unverified",
        "authority": "unverified",
        "age": "expired",
    }.get(scenario, "missing")
    assert blocked.decision == "blocked" and await reasons(w, blocked) == (expected,)
    assert blocked.assessments[1].state == "satisfied" and blocked.assessments[0].hard
    # A candidate revision dropping the outstanding requirement cannot weaken the in-force one.
    candidate = revise(p, revision=2, lifecycle_status="candidate", requirements=[rref(optional)])
    await service.profiles.install(w.request(), candidate)
    assert (await service.evaluate(w.request(), gate(w, task))).profile == reference(p)
    # Retain the exact requirement and profile revisions and change only the evidence.
    if scenario == "status":
        from eaief.model import InformationObject
        from eaief.ports.source_storage import source_data
        from eaief.services.sources.objects import ObjectWriter, object_head, save_head

        async with transaction(w.database.store, w.ctx) as unit:
            data = await source_data(unit)
            head = await object_head(data, original_source, "a.json")
            original = await (await unit.repository(InformationObject)).get(head.object_ref)
            updated = revise(original, revision=2, lifecycle_status="verified")
            writer = ObjectWriter(
                w.ctx,
                w.service.ids,
                original_source,
                original.provenance.access_decision,
                w.database.clock.now(),
            )
            obj = await writer.append(unit, updated, "Workshop review verified the stored record.")
            await save_head(data, original_source, revise(head, object_ref=asdict(obj)))
        await catalog.derive(original_source)
    else:
        predicate = required.selector.predicate
        await source(
            catalog,
            {"independent": finding(subjects, True) | {"predicate": predicate}},
            subjects,
            predicate,
        )
    catalog.later()
    positive = await service.evaluate(w.request(), gate(w, task))
    assert positive.profile == blocked.profile and positive.assessments[0].requirement == reference(
        required
    )
    assert positive.decision == "ready" and positive.assessments[0].evidence
    if scenario == "sources":
        assert len(positive.assessments[0].evidence) >= 2


async def test_conflict_beats_weaker_evidence(world):
    w = world
    catalog, service = await workshop(w)
    pair = ("North", "South")
    for name, value, status in (
        ("signed", True, "final"),
        ("denied", False, "final"),
        ("draft", True, "draft"),
    ):
        await source(catalog, {name: finding(pair, value, status)}, pair)
        catalog.later()
    task = w.target("task", "tsk")
    await register(w, service, task, spec(w), (requirement(w),))
    report = await service.evaluate(w.request(), gate(w, task))
    assert report.decision == "blocked" and await reasons(w, report) == ("conflicting",)
    assert not report.evidence


async def test_denied_witness_and_absence_have_the_same_public_result(world, monkeypatch, caplog):
    w = world
    catalog, service = await workshop(w)
    viewer = w.target(prefix="pri")
    await w.identity.create_principal(w.request(), viewer, "Authorized inspector", ())
    task = w.target("task", "tsk")
    r = requirement(w)
    await register(w, service, task, spec(w), (r,))
    command = gate(w, task)
    absent = await service.evaluate(w.request(), command)
    raw = ManifestEntry.document

    def acl(e):
        doc = raw(e).unpack()
        if e.locator == "private inspection.json":
            doc["metadata"]["acl"] = [viewer.id]
        return JsonObject(doc)

    monkeypatch.setattr(ManifestEntry, "document", acl)
    src = await source(
        catalog,
        {"private inspection": finding(("North", "South"), "Protected raw conclusion")},
        ("North", "South"),
    )
    catalog.later()
    (secret,) = await witnesses(w)
    authorized = replace(w.request(), principal=viewer.id)
    observed = await service.evaluate(authorized, revise(command, created_by=viewer.id))
    assert observed.decision == "ready" and observed.evidence == (secret[1],)
    limited = w.request()
    caplog.clear()
    hidden = await service.evaluate(limited, command)
    assert hidden.gaps == absent.gaps and hidden.assessments == absent.assessments
    assert hidden.decision == absent.decision == "blocked" and not hidden.evidence
    query = ReportGap(
        **meta(w, "cmd"),
        idempotency_key=w.service.ids.new("req"),
        task=task,
        requirement=reference(r),
        detail="Read this gap",
    )
    with pytest.raises(MissingRecord) as exc:
        await service.report_gap(w.request(), query, reference(observed))
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        gap = await (await unit.repository(Gap)).get(hidden.gaps[0])
        assert gap.reason == "missing"
        events = [
            Event.model_validate_json(row)
            for row in await unit.scope.db.scalars(
                select(outbox.c.wire).where(outbox.c.subject.in_([gap.id, hidden.id]))
            )
        ]
        assert {e.type for e in events} == {"eaief.gap.changed.v1", "eaief.gate.evaluated.v1"}
    delivered = " ".join(
        [
            hidden.model_dump_json(),
            gap.model_dump_json(),
            str(exc.value),
            caplog.text,
            *[e.model_dump_json() for e in events],
        ]
    )
    for protected in (
        src.id,
        secret[0].id,
        secret[0].object_ref.id,
        "private inspection",
        "Protected raw conclusion",
    ):
        assert protected not in delivered

    # A second, hidden source cannot raise a visible corroboration count.
    await source(
        catalog,
        {"public finding": finding(("North", "South"), "Protected raw conclusion")},
        ("North", "South"),
    )
    catalog.later()
    stronger = requirement(w)
    stronger = revise(
        stronger,
        evidence_rule=stronger.evidence_rule.model_dump(mode="json") | {"independent_sources": 2},
    )
    next_task = w.target("task", "tsk")
    await register(w, service, next_task, spec(w, "two-source inspection"), (stronger,))
    check = gate(w, next_task)
    single = await service.evaluate(w.request(), check)
    assert single.decision == "blocked" and await reasons(w, single) == ("unverified",)
    two = await service.evaluate(w.request(authorized), revise(check, created_by=viewer.id))
    assert two.decision == "ready" and len(two.evidence) == 2


async def test_required_conclusion_cannot_hide_an_open_conflict(world):
    w = world
    catalog, service = await workshop(w)
    pair = ("North", "South")
    task = w.target("task", "tsk")
    s = spec(w, fields=JsonObject({"left": pair[0], "right": pair[1], "approval": True}))
    r = requirement(w)
    r = revise(r, selector=r.selector.model_dump(mode="json") | {"conclusion_field": "approval"})
    await register(w, service, task, s, (r,))
    cmd = gate(w, task)
    denial = await source(catalog, {"denial": finding(pair, False)}, pair)
    catalog.later()
    assert await reasons(w, await service.evaluate(w.request(), cmd)) == ("missing",)
    await source(catalog, {"approval": finding(pair, True)}, pair)
    catalog.later()
    both = await service.evaluate(w.request(), cmd)
    assert both.decision == "blocked" and await reasons(w, both) == ("conflicting",)
    assert not both.evidence
    retired = await catalog.sources.configure(
        w.request(),
        denial,
        catalog.configuration({"denial": finding(pair, False, "withdrawn")}),
        {},
    )
    await catalog.ingest(retired)
    await catalog.derive(retired)
    catalog.later()
    allowed = await service.evaluate(w.request(), cmd)
    assert allowed.decision == "ready" and allowed.assessments[0].conclusions == ("true",)


async def test_terminal_enrichment_records_cannot_waive_missing_evidence(world):
    from eaief.model import EnrichmentRun

    w = world
    catalog, service = await workshop(w)
    task = w.target("task", "tsk")
    await register(w, service, task, spec(w), (requirement(w),))
    cmd = gate(w, task)
    for why in ("budget_exhausted", "round_limit", "deadline"):
        record = EnrichmentRun(
            **meta(w, "enr"),
            task=task,
            rounds=(),
            stop_reason=why,
            elapsed_microseconds=0,
            spend=(),
        )
        async with transaction(w.database.store, w.ctx) as unit:
            await (await unit.repository(EnrichmentRun)).append(record, 0)
        blocked = await service.evaluate(w.request(), cmd)
        assert blocked.decision == "blocked" and await reasons(w, blocked) == ("missing",)
    await source(catalog, {"finding": finding(("North", "South"), True)}, ("North", "South"))
    catalog.later()
    ready = await service.evaluate(w.request(), cmd)
    assert ready.decision == "ready" and ready.evidence


@pytest.mark.parametrize("optional", (True, False), ids=("optional", "hard"))
async def test_unknown_field_on_predicate_and_entity_key(world, optional):
    from tests.oracles.sufficiency import unknown_applicability

    w = world
    catalog, service = await workshop(w)
    pair = ("North", "South")
    await source(catalog, {"record": finding(pair, True)}, pair)
    catalog.later()
    for field_state in ("absent", "ambiguous"):
        for selector_kind in ("predicate", "entity"):
            if field_state == "absent" and selector_kind == "entity":
                continue  # A missing selector field is an ordinary unknown evidence gap.
            priority = (
                "optional"
                if optional
                else ("conditional" if selector_kind == "predicate" else "required")
            )
            hard = requirement(w)
            unknown = (
                requirement(
                    w,
                    priority=priority,
                    condition=Predicate(field="register", operator="eq", operand="primary"),
                )
                if selector_kind == "predicate"
                else revise(
                    requirement(w, priority=priority),
                    selector=hard.selector.model_dump(mode="json")
                    | {"subject_fields": ["register"], "entity_mapping": True},
                )
            )
            task = w.target("task", "tsk")
            s = spec(w, f"{priority} {selector_kind} {field_state}")
            if field_state == "ambiguous":
                s = revise(s, ambiguities=[{"field": "register", "question": "Which register?"}])
            await register(w, service, task, s, (hard, unknown))
            report = await service.evaluate(w.request(), gate(w, task))
            gaps = await reasons(w, report)
            assert len(gaps) == 1
            assert (
                report.decision,
                gaps[0],
                len(report.conditions),
                bool(report.awaited_input),
            ) == unknown_applicability(priority, True)
            assert all(unknown.id in condition for condition in report.conditions)
