"""Load the distribution's English profiles and score the construction-time answers."""

import json
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

import pytest

from eaief.model import JsonObject
from eaief.services.budget import BudgetLedger
from eaief.services.requirements import Enrichment, PlanTemplates, RoundBudget
from eaief.services.retrieval import GovernedIndex
from eaief.services.retrieval.plans import Retrieval
from tests.acceptance.test_retrieval_findings import plan_for
from tests.catalog.examples import builtin_binding, finding, local_source
from tests.integration.test_budget_ledger import STAGE, definition, observation, quantity
from tests.integration.test_entity_candidates import entity
from tests.oracles.default_profiles import S2, policy_cases
from tests.requirements.examples import gate, reasons, revise, source, spec, workshop

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-05", "AC-06", "AC-07"),
    pytest.mark.case("T-AC05-P", "T-AC06-R"),
]
ROOT = Path(__file__).resolve().parents[2] / "datasets/requirement-profiles"
PAIR = ("North station", "South station")


@pytest.mark.parametrize("case", policy_cases(9735), ids=lambda c: c[2])
async def test_default_s1_matrix(world, case):
    w = world
    catalog, service = await workshop(w)
    _, label, mode, decision = case
    profile = await service.profiles.install_configured(w.request(), ROOT / "s1.json")

    def policy(value, status="final", subjects=PAIR):
        return finding(subjects, value, status) | {"predicate": "inspection-policy"}

    glossary = "A signed inspection is required."
    if mode == "absent":
        rows = {"policy": policy(glossary, subjects=("Other station",))}
    else:
        rows = {"policy": policy(glossary)}
    src = await source(catalog, rows, (*PAIR, "Other station"), "inspection-policy")
    if mode == "closed":
        catalog.later()
        src = await catalog.sources.configure(
            w.request(), src, catalog.configuration({"policy": policy(glossary, "withdrawn")}), {}
        )
        await catalog.ingest(src)
        await catalog.derive(src)
    sources = [src]
    if mode == "conflict":
        sources.append(
            await source(
                catalog, {"policy": policy("Signature is optional.")}, PAIR, "inspection-policy"
            )
        )
    # The policy question also asks for a directed finding. Opposite conclusions both answer it.
    if mode != "absent":
        await source(catalog, {"finding": finding(PAIR, mode != "negative")}, PAIR, "inspection")
    at = catalog.later()
    task = w.target("task", "tsk")
    specification = spec(
        w,
        profile.task_type,
        fields=JsonObject({"operator": PAIR[0], "site": PAIR[1], "question_kind": "finding"}),
    )
    await service.specifications.submit(w.request(), task, specification)
    cmd = gate(w, task, STAGE)
    ledger = BudgetLedger(w.service)
    await ledger.configure(w.request(), definition(w, task, "task", 5))

    policy_plan = revise(
        plan_for(w, tuple(sources), "policy", ("live",)), task=asdict(task), as_of=at.isoformat()
    )
    plans = PlanTemplates({member: (policy_plan,) for member in profile.requirements})
    loop = Enrichment(
        service,
        Retrieval(GovernedIndex(w.service), sources=catalog.sources),
        ledger,
        plans,
        RoundBudget(
            frozenset({"calls"}),
            lambda p: (quantity(len(p)),),
            lambda groups, q: observation(len(groups)),
        ),
    )
    result = await loop.run(w.request(), cmd, round_limit=2, deadline=at + timedelta(minutes=1))
    answers = [a.conclusions for a in result.report.assessments]
    passed = result.report.decision in ("ready", "conditional")
    print(
        f"S1 backend={w.database.name} seed=9735 case={mode} label={label} raw={answers} stored={result.report.decision} {'passed' if passed else 'withheld'}"
    )
    assert result.report.decision == decision and passed == (label == "supported")
    assert result.report.profile.id == profile.id
    if passed:
        assert answers[1] == (("false",) if mode == "negative" else ("true",))
    if mode == "conflict":
        assert "conflicting" in await reasons(w, result.report)


async def test_default_s2_periods_follow_resolved_entity_and_knowledge(world, tmp_path):
    w = world
    catalog, service = await workshop(w)
    profile = await service.profiles.install_configured(w.request(), ROOT / "s2.json")
    base = w.database.clock.now()
    metric = "Approved count"
    local = "station-17"
    key_subject = PAIR[0]
    await entity(w, catalog, key_subject, local)
    binding = builtin_binding(w.ctx.tenant, "definition")
    definition_doc = dict(
        subjects=[metric],
        predicate="definition",
        conclusion={"terms": ["approved"]},
        status="final",
        valid_from=base.isoformat(),
    )
    defsource = await catalog.source(
        {"definition": [definition_doc]}, (metric,), "definition", binding=binding
    )
    await catalog.ingest(defsource)
    await catalog.catalogue.derive(w.request(), defsource, binding.type_key)
    periods = ("Earlier period", "Later period")

    def reading(station, period, n):
        return finding((metric, station, period), n) | {
            "predicate": "observation",
            "start": base.isoformat(),
        }

    rows = {
        "early": reading(key_subject, periods[0], 10),
        "late": reading(key_subject, periods[1], 7),
        "lookalike": reading(PAIR[1], periods[1], 99),
    }
    inputs = await catalog.source(
        rows,
        (metric, *PAIR, *periods),
        "observation",
        binding=revise(catalog.binding, valid_from="start"),
    )
    await catalog.ingest(inputs)
    await catalog.derive(inputs)
    first = catalog.later()
    task = w.target("task", "tsk")
    fields = dict(
        metric=metric,
        station=local,
        reference=periods[0],
        comparison=periods[1],
        question_kind="change",
    )
    s = spec(w, profile.task_type, fields=JsonObject(fields))
    await service.specifications.submit(w.request(), task, s)
    cmd = gate(w, task, STAGE)

    loop = Enrichment(
        service,
        Retrieval(GovernedIndex(w.service), sources=catalog.sources),
        BudgetLedger(w.service),
        PlanTemplates({}),
        RoundBudget(
            frozenset({"calls"}),
            lambda plans: (quantity(len(plans)),),
            lambda groups, upper: observation(len(groups)),
        ),
    )

    async def check(i, known):
        description, expected, values = S2[i]
        report = await service.evaluate(w.request(), cmd, as_of=base, known_at=known)
        observed = tuple(c for a in report.assessments[2:4] for c in a.conclusions)
        print(
            f"S2 backend={w.database.name} case={description!r} raw_periods={observed} stored={report.decision}"
        )
        assert (report.decision, observed) == (expected, values)
        if i in (0, 2):
            result = await loop.run(
                w.request(),
                cmd,
                round_limit=2,
                deadline=w.database.clock.now() + timedelta(minutes=1),
                as_of=base,
                known_at=known,
            )
            assert result.run.stop_reason == ("sufficient" if i == 0 else "awaiting_input")
            assert not result.run.rounds and not result.run.spend
            assert result.report == report
        return report

    await check(0, first)
    catalog.later()
    rows["late"] = reading(key_subject, periods[1], 5)
    new = await catalog.sources.configure(w.request(), inputs, catalog.configuration(rows), {})
    await catalog.ingest(new)
    await catalog.derive(new)
    now = catalog.later()
    await check(1, now)
    await check(0, first)
    await service.specifications.submit(
        w.request(), task, revise(s, revision=2, fields=fields | {"question_kind": "causal"})
    )
    assert "missing" in await reasons(w, await check(5, now))
    await service.specifications.submit(
        w.request(),
        task,
        revise(
            s,
            revision=3,
            fields={k: v for k, v in fields.items() if k != "station"},
            ambiguities=[{"field": "station", "question": "Which station register?"}],
        ),
    )
    await check(2, now)
    await service.specifications.submit(w.request(), task, revise(s, revision=4))
    removed = await catalog.sources.configure(w.request(), defsource, catalog.configuration({}), {})
    await catalog.ingest(removed)
    await catalog.catalogue.derive(w.request(), removed, binding.type_key)
    await check(4, catalog.later())
    directory = tmp_path / "semantic"
    directory.mkdir()
    (directory / "context.json").write_text(
        json.dumps({"version": 1, "definitions": [definition_doc], "relations": []}),
        encoding="utf-8",
    )
    semantic_source = await local_source(catalog, directory, [metric], ["definition"])
    await catalog.catalogue.import_semantic_model(w.request(), semantic_source, "context.json")
    semantic = await check(1, catalog.later())
    assert semantic.assessments[0].state == "satisfied"
    await entity(w, catalog, PAIR[1], local, valid_from=base)
    assert "conflicting" in await reasons(w, await check(3, catalog.later()))
