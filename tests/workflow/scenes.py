"""Prepare evidence and profiles without submitting a second task ahead of the engine."""

import json
from dataclasses import replace
from types import SimpleNamespace

from eaief.model import Predicate, StrategyVersion
from eaief.services.requirements import Requirements
from eaief.services.requirements.store import reference
from eaief.services.verification import DeliveryGate, ProfilePolicy
from tests.acceptance.test_catalogue_findings import source_case
from tests.acceptance.test_context_projection import service
from tests.acceptance.test_verification_witnesses import record_verification
from tests.catalog.examples import finding
from tests.catalog.metrics import load_metric
from tests.contract.test_model_observation_recovery import MODEL
from tests.policy.examples import permit
from tests.requirements.examples import profile, requirement, source, spec, workshop

QUESTION = "Why did sample-count fall for the east kiln in period 2?"
PREDICATE = "sample-count-comparison"


async def metric_scene(world, tmp_path, case):
    known = 3 if "later" in case else 2
    missing = case == "s2-missing"
    w, tick, candidates, east, *_ = await load_metric(
        world, tmp_path, case.endswith("-model"), known=known, missing=missing
    )

    async def measure(period, at):
        return await w.catalogue.metric(
            world.request(), east, "sample-count", tick(period), tick(at)
        )

    first = await measure(1, known)
    second = await measure(2, 2)
    assert first.kind == "fact" and first.witnesses
    facts = {"period_1": first.value}
    if missing:
        assert second.kind == "unknown"
    else:
        assert second.kind == "fact" and second.witnesses
        facts["as_known_at_period_2"] = second.value
    if known == 3:
        corrected = await measure(2, 3)
        accepted = await w.resolve(east, "accepted", tick(1), tick(3))
        assert corrected.kind == accepted.kind == "fact"
        assert corrected.witnesses and accepted.witnesses
        facts.update(
            as_known_at_period_3=corrected.value,
            change_at_period_3=corrected.value - first.value,
            components=dict(
                accepted_change=corrected.value - accepted.value,
                definition_change=accepted.value - first.value,
            ),
            late_correction=corrected.value - second.value,
        )

    # The scripted caller sees a captured record made from the resolved readings.
    # The oracle is read separately and is never a source for the record or prompt.
    gates = Requirements(world.service, w.catalogue)
    context, adapter = await service(world, gates)
    context.destinations[adapter] = replace(context.destinations[adapter], model=MODEL)
    fields = dict(left=east, right="sample-count")
    s = spec(
        world, "Metric change", objective=QUESTION, criteria=("Explain the change.",), **fields
    )
    member = requirement(world, **fields, predicate=PREDICATE, description="A defined comparison")
    if case == "s2-clarify":
        member = requirement(
            world,
            **fields,
            predicate=PREDICATE,
            description="A confirmed comparison",
            priority="conditional",
            condition=Predicate(field="compare", operator="eq", operand="Yes"),
        )
    policy = profile(world, s, (member,))
    await gates.profiles.install(world.request(), policy, (member,))
    if not missing:
        record = finding(s.subjects, facts) | {"predicate": PREDICATE}
        await source(w, {"comparison": record}, s.subjects, PREDICATE)
    w.later()
    verification = await record_verification(context, w, world)
    verification.policies[reference(policy), s.task_type] = ProfilePolicy(
        StrategyVersion(name="Test profile", version="1"), "routine"
    )
    key = json.loads((tmp_path / "scenario" / "S2" / "answer-key.json").read_bytes())
    assert (QUESTION, candidates, east) == (
        key["question"],
        key["ambiguous_key"]["kiln"],
        key["entity"],
    )
    expected = {"period_1": key["period_1"], "as_known_at_period_2": key["as_known_at_period_2"]}
    if known == 3:
        expected = {
            k: v for k, v in key.items() if k not in {"question", "ambiguous_key", "entity"}
        }
    return SimpleNamespace(
        w=world,
        s=s,
        ctx=context,
        adapter=adapter,
        gate=DeliveryGate(verification),
        catalogue=w,
        facts=facts,
        expected=expected,
    )


async def inspection_scene(
    world, tmp_path, definition, *, retrieve=False, second=False, knowledge=()
):
    template = None
    if definition:
        w, questions = await source_case(world, tmp_path)
        pair = tuple(definition["subjects"])
        assert any(tuple(q["subjects"]) == pair for q in questions)
        predicate = definition["predicate"]
        s = spec(world, "Joint use finding", left=pair[0], right=pair[1])
        requested = requirement(
            world, left=pair[0], right=pair[1], predicate=predicate, priority="optional"
        )
        protocol = "inspection-protocol"
        mandatory = requirement(world, left=pair[0], right=pair[1], predicate=protocol)
        await source(
            w,
            {"Protocol": finding(pair, "A signed review is required.") | {"predicate": protocol}},
            pair,
            protocol,
        )
        members = (requested, mandatory)
        gates = Requirements(world.service, w.catalogue)
    else:
        w, gates = await workshop(world)
        s = spec(world)
        members = (requirement(world),)
        src = await source(w, {"inspection": finding(s.subjects, "X")}, s.subjects)
        if second:
            # The same finding from an independent source, readable when the first is erased.
            await source(w, {"repeat": finding(s.subjects, "X")}, s.subjects)
        if retrieve:
            from tests.acceptance.test_retrieval_findings import plan_for
            from tests.requirements.examples import revise

            (member,) = members
            members = (
                revise(
                    member,
                    selector=member.selector.model_dump(mode="json") | {"channel": "retrieval"},
                ),
            )
            template = plan_for(world, (src,), "inspection", ("live",))
    w.later()
    now = world.database.clock.now()
    resolved = await w.resolve(pair, predicate, now, now) if definition else None
    context, adapter = await service(world, gates)
    context.destinations[adapter] = replace(context.destinations[adapter], model=MODEL)
    if knowledge:
        from eaief.services.knowledge import KnowledgeUse
        from tests.integration.test_knowledge_ordering import RULES

        context.knowledge = KnowledgeUse(world.service, RULES)
    policy = profile(world, s, members, knowledge=knowledge)
    await gates.profiles.install(world.request(), policy, members)
    verification = await record_verification(context, w, world)
    verification.policies[reference(policy), s.task_type] = ProfilePolicy(
        StrategyVersion(name="S1" if definition else "Test profile", version="1"), "routine"
    )
    await world.install(
        permit("*"),
        {"id": "S1-ordinary-reader", "effect": "forbid", "action": "delivery.raw.read"},
        destinations={context.destinations[adapter].resource.id: "restricted"},
    )
    return SimpleNamespace(
        w=world,
        s=s,
        ctx=context,
        adapter=adapter,
        gate=DeliveryGate(verification),
        catalogue=w,
        verify=verification,
        resolved=resolved,
        template=template,
    )
