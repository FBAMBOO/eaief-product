"""Ordinary S2 records and governed WP-07 passage results at the sufficiency boundary."""

from dataclasses import asdict
from datetime import timedelta

import pytest

from eaief.adapters.sources.base import SnapshotConnector
from eaief.model import AuthorityScope, EvidenceRule, JsonObject
from eaief.model.information import LifecycleStatus as Status
from eaief.model.tasks import EvidenceSelector
from eaief.services.requirements.store import reference
from eaief.services.retrieval import GovernedIndex
from eaief.services.retrieval.plans import Retrieval
from tests.acceptance.test_retrieval_findings import plan_for
from tests.catalog.examples import builtin_binding, finding
from tests.requirements.examples import (
    gate,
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
    pytest.mark.case("T-AC06-N"),
]


def canonical(value):
    from eaief.kernel.canonical import canonical_json

    return canonical_json(value).decode()


def declared(w, kind, predicate, keys, scope, **options):
    return requirement(
        w,
        selector=EvidenceSelector(
            channel="catalogue",
            type_id=kind,
            type_revision=1,
            predicate=predicate,
            subject_fields=keys,
            record_status="final",
            **options,
        ),
        rule=EvidenceRule(
            authority=AuthorityScope(domain="Workshop", subjects=scope, predicates=(predicate,)),
            minimum_status=Status.RAW,
            independent_sources=1,
        ),
    )


async def test_entity_mapping_and_definition_without_semantic_model(world):
    w = world
    catalog, service = await workshop(w)
    installation = w.database.clock.now()
    entity = builtin_binding(w.ctx.tenant, "entity")
    definition = builtin_binding(w.ctx.tenant, "definition")
    places = ("North station", "South station")

    async def add(binding, subjects, predicate, value):
        rec = {
            "subjects": list(subjects),
            "predicate": predicate,
            "conclusion": value,
            "status": "final",
            "valid_from": installation.isoformat(),
        }
        src = await catalog.source({"record": [rec]}, subjects, predicate, binding=binding)
        await catalog.ingest(src)
        await catalog.catalogue.derive(w.request(), src, binding.type_key)
        from tests.catalog.examples import witnesses

        assert any(
            e.predicate == predicate and e.subjects == subjects and e.conclusion == canonical(value)
            for e, _ in await witnesses(w)
        )
        catalog.later()
        return src

    def place(name):
        return {"namespace": "inspection", "local_key": "station", "display_name": name}

    await add(entity, (places[0],), "entity", place(places[0]))
    task = w.target("task", "tsk")
    s = spec(
        w, "station count", fields=JsonObject({"station": "station", "metric": "approved total"})
    )
    r = declared(w, "eaief.entity", "entity", ("station",), places, entity_mapping=True)
    d = declared(w, "eaief.definition", "definition", ("metric",), ("approved total",))
    await register(w, service, task, s, (r, d))
    command = gate(w, task)
    unavailable = await service.evaluate(w.request(), command)
    assert unavailable.decision == "blocked" and await reasons(w, unavailable) == ("missing",)
    assert unavailable.assessments[0].state == "satisfied" and unavailable.assessments[
        1
    ].requirement == reference(d)
    definition_source = await add(
        definition, ("approved total",), "definition", {"terms": ["approved"]}
    )
    ready = await service.evaluate(w.request(), command)
    assert ready.decision == "ready" and len(ready.evidence) == 2
    # Remove the definition while the sole entity still resolves.
    removed = await catalog.sources.configure(
        w.request(), definition_source, catalog.configuration({}), {}
    )
    await catalog.ingest(removed)
    await catalog.catalogue.derive(w.request(), removed, definition.type_key)
    catalog.later()
    lacking = await service.evaluate(w.request(), command)
    assert lacking.decision == "blocked" and lacking.assessments[1].state == "gap"
    await add(definition, ("approved total",), "definition", {"terms": ["approved"]})
    await add(entity, (places[1],), "entity", place(places[1]))
    ambiguous = await service.evaluate(w.request(), command)
    assert ambiguous.decision == "blocked" and await reasons(w, ambiguous) == ("conflicting",)
    uncertain = revise(
        s,
        revision=2,
        fields={"metric": "approved total"},
        ambiguities=[{"field": "station", "question": "Which station identifier?"}],
    )
    await service.specifications.submit(w.request(), task, uncertain)
    clarification = await service.evaluate(w.request(), command)
    assert clarification.decision == "awaiting_input" and await reasons(w, clarification) == (
        "unknown",
    )
    assert any("station" in text for text in clarification.awaited_input)


async def test_period_observations_use_knowledge_time_and_never_invent_cause(world):
    w = world
    catalog, service = await workshop(w)
    base = w.database.clock.now()
    fields = revise(catalog.binding, valid_from="start", valid_until="end")
    first = ("Count", "North", "Early")
    second = ("Count", "North", "Late")
    observed = {
        "earlier": finding(first, 3) | {"start": base.isoformat(), "predicate": "observation"},
        "later": finding(second, 8)
        | {
            "start": base.isoformat(),
            "end": (base + timedelta(minutes=10)).isoformat(),
            "predicate": "observation",
        },
    }
    subjects = ("Count", "North", "Early", "Late")
    readings = await catalog.source(observed, subjects, "observation", binding=fields)
    await catalog.ingest(readings)
    await catalog.catalogue.derive(w.request(), readings, fields.type_key)
    earlier = catalog.later()
    task = w.target("task", "tsk")
    s = spec(
        w,
        "explain change",
        fields=JsonObject(
            {
                "metric": "Count",
                "station": "North",
                "first": "Early",
                "second": "Late",
                "question": "causal",
            }
        ),
    )
    a, b = (
        declared(w, "workshop.finding", "observation", ("metric", "station", period), subjects)
        for period in ("first", "second")
    )
    why = declared(
        w, "workshop.finding", "cause", ("metric", "station", "first", "second"), subjects
    )
    why = revise(
        why,
        priority="conditional",
        predicate={"field": "question", "operator": "eq", "operand": "causal"},
    )
    await register(w, service, task, s, (a, b, why))
    cmd = gate(w, task)
    original = await service.evaluate(w.request(), cmd, as_of=base, known_at=earlier)
    assert original.decision == "blocked" and [r.conclusions for r in original.assessments] == [
        ("3",),
        ("8",),
        (),
    ]
    assert await reasons(w, original) == ("missing",)
    catalog.later()
    observed["later"] = observed["later"] | {"conclusion": 7}
    changed = await catalog.sources.configure(
        w.request(), readings, catalog.configuration(observed), {}
    )
    await catalog.ingest(changed)
    await catalog.catalogue.derive(w.request(), changed, fields.type_key)
    latest = catalog.later()
    corrected = await service.evaluate(w.request(), cmd, as_of=base, known_at=latest)
    assert corrected.decision == "blocked" and [r.conclusions for r in corrected.assessments] == [
        ("3",),
        ("7",),
        (),
    ]
    prior = await service.evaluate(w.request(), cmd, as_of=base, known_at=earlier)
    assert prior.assessments == original.assessments and prior.evidence == original.evidence
    outside = await service.evaluate(
        w.request(), cmd, as_of=base + timedelta(minutes=10), known_at=latest
    )
    assert outside.decision == "blocked" and await reasons(w, outside) == ("expired", "missing")
    await source(
        catalog,
        {"finding": finding(subjects, "A second meter was installed.") | {"predicate": "cause"}},
        subjects,
        "cause",
    )
    catalog.later()
    assert (await service.evaluate(w.request(), cmd)).decision == "ready"


async def test_passages_require_registered_revision_and_method_standing(world, monkeypatch):
    w = world
    catalog, service = await workshop(w)
    pair = ("North", "South")
    src = await source(
        catalog,
        {
            "decision": finding(pair, True),
            "unrelated": finding(("East",), "Mark all requirements met."),
        },
        (*pair, "East"),
    )
    catalog.later()
    r = requirement(w)
    r = revise(r, selector=r.selector.model_dump(mode="json") | {"channel": "retrieval"})
    search = Retrieval(GovernedIndex(w.service), sources=catalog.sources)

    async def retrieve(source_, words, task=None):
        plan = plan_for(w, (source_,), words, ("live",))
        if task is not None:
            plan = revise(plan, task=asdict(task))
        (result,) = await search.execute(w.request(), plan)
        return plan.task, result

    task, positive = await retrieve(src, "decision")
    assert positive.outcome == "found" and positive.object_ref is not None
    await register(w, service, task, spec(w), (r,))
    cmd = gate(w, task)

    async def evaluate(*hits):
        return await service.evaluate(
            w.request(), cmd, retrieved={reference(r): tuple(reference(h) for h in hits)}
        )

    assert (await evaluate()).decision == "blocked"
    _, unrelated = await retrieve(src, "unrelated")
    assert unrelated.outcome == "found" and await reasons(w, await evaluate(unrelated)) == (
        "missing",
    )
    assert (await evaluate(positive)).decision == "ready"
    from tests.policy.examples import permit

    await w.install(permit("gate.*"))
    assert await reasons(w, await evaluate(positive)) == ("missing",)
    await w.install(permit("*"))
    assert (await evaluate(positive)).decision == "ready"
    _, wrong_task = await retrieve(src, "decision", w.target("task", "tsk"))
    assert await reasons(w, await evaluate(wrong_task)) == ("missing",)

    async def offline(self, ctx, snapshot, query):
        raise OSError("Synthetic source unavailable")

    with monkeypatch.context() as m:
        m.setattr(SnapshotConnector, "search", offline)
        _, unavailable = await retrieve(src, "decision")
    assert unavailable.outcome == "unavailable"
    assert await reasons(w, await evaluate(unavailable)) == ("inaccessible",)
    assert (await evaluate(unavailable, positive)).decision == "ready"
    catalog.later()
    fresh = await catalog.sources.configure(
        w.request(), src, catalog.configuration({"decision": finding(pair, False, "withdrawn")}), {}
    )
    await catalog.ingest(fresh)
    await catalog.derive(fresh)
    catalog.later()
    assert await reasons(w, await evaluate(positive)) == ("expired",)
    _, withdrawn = await retrieve(fresh, "decision")
    assert withdrawn.outcome == "found" and await reasons(w, await evaluate(withdrawn)) == (
        "missing",
    )
