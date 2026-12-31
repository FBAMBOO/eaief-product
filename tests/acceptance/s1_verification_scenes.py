"""Real sources, packages and scripted calls for the generated S1 verification edition."""

import json
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import timedelta
from types import SimpleNamespace

from eaief.adapters.models.scripted import ScriptedExchanges, ScriptExchange, ScriptRevision
from eaief.kernel.canonical import canonical_json
from eaief.model import (
    AnswerSpan,
    ContextPackage,
    JsonObject,
    ModelObservation,
    RecordFormat,
    StrategyVersion,
)
from eaief.model.context_address import content_address, context_ref
from eaief.model.port_types import ModelMessage, ModelRequest
from eaief.model.verification import CitationQuestion, CitationSegment
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.services.budget import BudgetedCalls, BudgetLedger, CallBudget
from eaief.services.context.citation_call import CitationVerdict, render_question
from eaief.services.context.render import render_package
from eaief.services.knowledge import KnowledgeUse
from eaief.services.requirements import Requirements
from eaief.services.requirements.store import reference
from eaief.services.retrieval.citations import evidence_segments
from eaief.services.verification import (
    DeliveryGate,
    EntailmentModel,
    Formats,
    FormatVersion,
    InstalledVerifier,
    ProfilePolicy,
)
from tests.acceptance.test_catalogue_findings import source_case
from tests.acceptance.test_context_projection import command, service
from tests.acceptance.test_verification_delivery import raw, scene
from tests.acceptance.test_verification_verifiers import numeric_type
from tests.acceptance.test_verification_witnesses import record_verification
from tests.catalog.examples import finding, witnesses
from tests.contract.test_model_observation_recovery import MODEL
from tests.contract.test_scripted_provider import provider as scripted_provider
from tests.integration.test_budget_ledger import definition as budget_definition
from tests.integration.test_budget_ledger import expiry, quantity
from tests.integration.test_knowledge_ordering import RULES
from tests.oracles.s1_verification import EDITION
from tests.oracles.verification_delivery import parts_from_wire
from tests.policy.examples import permit
from tests.requirements.examples import gate, register, requirement, revise, source, spec


async def configure_format(t, numeric=False):
    formats = json.loads((EDITION / "formats.json").read_bytes())
    params = dict(
        name="S1 published finding",
        version="1",
        type_id=t.catalogue.key.name,
        type_version=t.catalogue.key.version,
        type_revision=1,
        **formats["record"],
    )
    if numeric:
        params["numeric"] = formats["numeric"]
        t.verify.verifiers += (
            InstalledVerifier.load(
                StrategyVersion(name="numeric-recomputation", version="1"),
                frozenset({"numeric"}),
                needs_format=True,
                timeout=2,
            ),
        )
    fmt = RecordFormat.model_validate_json(canonical_json(params))
    digest = await Formats(t.ctx.policy).register(t.w.request(), fmt)
    t.verify.formats = (FormatVersion(fmt.name, fmt.version, digest),)


async def case_041(w, root, definition, knowledge):
    cat, questions = await source_case(w, root)
    pair = tuple(definition["subjects"])
    predicate = definition["predicate"]
    gates = Requirements(w.service, cat.catalogue)
    ctx, adapter = await service(w, gates)
    ctx.knowledge = KnowledgeUse(w.service, RULES) if knowledge else None
    ctx.destinations[adapter] = replace(ctx.destinations[adapter], model=MODEL)
    await w.install(
        permit("*"),
        {"id": "S1-ordinary-reader", "effect": "forbid", "action": "delivery.raw.read"},
        destinations={ctx.destinations[adapter].resource.id: "restricted"},
    )
    task = w.target("task", "tsk")
    s = spec(w, kind="Joint use finding", left=pair[0], right=pair[1])
    requested = requirement(
        w, left=pair[0], right=pair[1], predicate=predicate, priority="optional"
    )
    protocol = "inspection-protocol"
    mandatory = requirement(w, left=pair[0], right=pair[1], predicate=protocol)
    await source(
        cat,
        {"Protocol": finding(pair, "A signed review is required.") | {"predicate": protocol}},
        pair,
        protocol,
    )
    cat.later()
    profile = await register(w, gates, task, s, (requested, mandatory), knowledge=knowledge)
    g = gate(w, task)
    await gates.evaluate(w.request(), g)
    package = await ctx.project(w.request(), command(w, task, g.stage, adapter))
    assert isinstance(package, ContextPackage)
    now = w.database.clock.now()
    resolved = await cat.resolve(pair, predicate, now, now)
    assert any(tuple(q["subjects"]) == pair for q in questions)
    verification = await record_verification(ctx, cat, w)
    verification.policies[reference(profile), s.task_type] = ProfilePolicy(
        StrategyVersion(name="S1", version="1"), "routine"
    )
    return SimpleNamespace(
        w=w,
        task=task,
        stage=g.stage,
        s=s,
        ctx=ctx,
        adapter=adapter,
        package=package,
        verify=verification,
        gate=DeliveryGate(verification),
        catalogue=cat,
        profile=profile,
        resolved=resolved,
    )


@asynccontextmanager
async def prepare(w, root, definition, knowledge=()):
    typ = definition["type"]
    assert not knowledge or typ == "case-041"
    if typ == "entailment":
        t = await scene(w, value=definition["passage"])
        ledger = BudgetLedger(w.service)
        await ledger.configure(w.request(), budget_definition(w, t.task, "task", 12))
        t.calls = BudgetedCalls(ledger, {"completion": frozenset({"calls"})})
        t.verify.verifiers += (
            InstalledVerifier.load(
                StrategyVersion(name="citation-entailment", version="1"),
                frozenset({"entailment"}),
                needs_format=True,
                timeout=20,
            ),
        )
        await configure_format(t)
        yield t
        return
    if typ == "case-041":
        t = await case_041(w, root, definition, knowledge)
    elif typ == "numeric":
        t = await scene(w, value=definition["value"], configure_type=numeric_type)
    else:
        t = await scene(
            w,
            value=definition.get("value", "sealed") if typ == "records" else "sealed",
            predicates=definition.get("predicates", ("inspection",)),
        )
    await configure_format(t, numeric=typ == "numeric")
    if len(definition.get("predicates", ())) > 1:
        await source(t.catalogue, {"External": finding(t.s.subjects)}, t.s.subjects)
        t.outside = next(ref for e, ref in await witnesses(w) if e.locator == "External.json")
        assert t.outside not in {item.evidence for item in t.package.items}
    yield t


async def historical_package(t, row, subjects=None):
    """Preserve the observed bytes of a contextual record, then evaluate at the declared clocks."""
    w, cat = t.w, t.catalogue
    subjects = t.s.subjects if subjects is None else subjects
    start = cat.later()
    end = start + timedelta(minutes=5)
    predicate = row.get("predicate", "inspection")
    original = finding(subjects, row["value"], row["status"]) | {
        "predicate": predicate,
        "start": start.isoformat(),
        "end": end.isoformat(),
    }
    binding = revise(cat.binding, valid_from="start", valid_until="end")
    records = {row["label"]: original}
    if row["period"] == "conflict":
        records["Contrary final"] = original | {"conclusion": "open"}
    origin = await cat.source(
        records, subjects, predicate, binding=binding, domain=row["authority"]
    )
    await cat.ingest(origin)
    cat.later()
    await cat.derive(origin)
    known = cat.later()
    refs = {e.locator: r for e, r in await witnesses(w)}
    t.historical = refs[row["label"] + ".json"]
    async with transaction(w.database.store, w.ctx, False) as unit:
        extra = [
            i
            for name in records
            for i in (
                await evidence_segments(unit, w.ctx, refs[name + ".json"], start, known)
            ).items
        ]
    at = start
    if row["period"] == "future":
        at = start - timedelta(microseconds=1)
    elif row["period"] == "expired":
        at = end
    elif row["period"] == "late":
        known = start
    elif row["period"] == "superseded":
        new = await cat.sources.configure(
            w.request(),
            origin,
            cat.configuration({row["label"]: original | {"conclusion": "replacement"}}),
            {},
        )
        await cat.ingest(new)
        await cat.derive(new)
        known = cat.later()
    package = revise(
        t.package,
        revision=t.package.revision + 1,
        predecessor=asdict(context_ref(t.package)),
        as_of=at.isoformat(),
        known_at=known.isoformat(),
        items=[i.model_dump(mode="json") for i in (*t.package.items, *extra)],
    )
    t.package = revise(package, content_digest=content_address(package))
    async with transaction(w.database.store, w.ctx) as unit:
        await (await context_data(unit)).append(t.package)


def wire(t, answer):
    if answer["form"] == "raw":
        (text,) = answer["parts"]
        return text
    parts = []
    for template in answer["parts"]:
        if "text" in template:
            parts.append(template)
            continue
        fields = dict(template)
        citation = fields.pop("citation", None)
        if citation is not None:
            if citation == "member":
                ev = getattr(t, "member", None) or next(
                    i.evidence for i in t.package.items if i.predicate == fields["predicate"]
                )
            else:
                ev = getattr(t, citation)
            fields["citations"] = [{"evidence": asdict(ev), "pointer": "/conclusion"}]
            if fields["kind"] == "numeric":
                fields["operands"] = [
                    {"evidence": asdict(ev), "pointer": "/conclusion/" + p}
                    for p in ("first", "second")
                ]
        if "gap" in fields:
            if t.package.open_gaps:
                fields["gap"] = asdict(t.package.open_gaps[0].gap)
            else:
                fields.pop("gap")
        parts.append({"claim": fields})
    return raw(*parts)


def scripted(t, text, schema, answer):
    package = t.package
    expected = ModelRequest(
        model=package.model_name,
        messages=(ModelMessage(role="user", content=text),),
        stream=False,
        context=context_ref(package),
        classification=package.classification,
        output_schema=schema,
    )
    script = ScriptedExchanges(
        ScriptRevision(
            revision=1,
            exchanges=(ScriptExchange(request=expected, steps=(JsonObject({"text": answer}),)),),
        )
    )
    model = scripted_provider(t.w, t.ctx.destinations[t.adapter].resource, script)
    model.context_inputs = t.ctx
    return model


async def observe_script(t, text):
    model = scripted(t, render_package(t.package), t.package.output_schema, text)
    result = await model.complete_context(
        t.w.request(), t.task, t.package.stage, t.adapter, context_ref(t.package)
    )
    observed = await model.readback(t.w.request(), result.observation.id)
    assert (
        result.final
        and observed.output == text
        and observed.call.adapter_version.endswith("+script.1")
    )
    return result.observation


async def script_verdict(t, reference, raw_answer, verdict):
    # Address the original claim and exact package member independently of the verifier.
    ((start, end, _),) = parts_from_wire(raw_answer.encode())
    (item,) = t.package.items
    question = CitationQuestion(
        observation=reference,
        span=AnswerSpan(start=start, end=end),
        segments=(CitationSegment(evidence=item.evidence, locator=item.locator),),
    )
    async with transaction(t.w.database.store, t.w.ctx, False) as unit:
        observation = await (await unit.repository(ModelObservation)).get(reference)
    rendered = render_question(question, t.package, observation)
    model = scripted(
        t,
        rendered,
        JsonObject(CitationVerdict.model_json_schema()),
        json.dumps({"verdict": verdict}, separators=(",", ":")),
    )

    def budget(ctx, task, stage):
        return CallBudget(task, stage, (quantity(1),), expiry(t.w))

    t.verify.entailment = EntailmentModel(t.ctx, t.calls, model, t.adapter, budget)
