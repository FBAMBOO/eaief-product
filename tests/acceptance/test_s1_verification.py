"""Enact the frozen S1 scripts and measure retained and delivered claims on each store."""

import json
from dataclasses import asdict, replace

import pytest

from eaief.model import Evidence, Gap
from eaief.ports import transaction
from tests.acceptance.s1_verification_scenes import (
    historical_package,
    observe_script,
    prepare,
    script_verdict,
    wire,
)
from tests.acceptance.test_verification_delivery import publish, release
from tests.oracles.s1_trace import source_binding, trace_delivery
from tests.oracles.s1_verification import EDITION, capture, key, presence, score
from tests.policy.examples import permit
from tests.requirements.examples import revise

SCRIPTS = json.loads((EDITION / "claims.json").read_bytes())
pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-19"),
    pytest.mark.ac("AC-17"),
    pytest.mark.case("S1-verification"),
]


def scenario_batches():
    for group, definition in SCRIPTS["scenes"].items():
        names = tuple(a["id"] for a in SCRIPTS["answers"] if a["scene"] == group)
        # Each pair of governed entailment calls has its own fixture and unchanged watchdog.
        width = {"entailment": 2, "numeric": 3}.get(definition["type"], len(names))
        for start in range(0, len(names), width):
            label = group if width == len(names) else f"{group}-{1 + start // width}"
            yield pytest.param(group, names[start : start + width], id=label)


async def check_041(t, answer, ref, row, assessed):
    ((claim, assessment),) = assessed
    assert (
        claim.subjects == tuple(t.s.subjects) and claim.predicate == answer["parts"][0]["predicate"]
    )
    reproduced = await t.ctx.reproduce(t.w.request(), t.task, row.input_record)
    assert reproduced.state == "available"
    model_input = json.loads(reproduced.wire)["messages"][0]["content"]
    assert all(subject in model_input for subject in claim.subjects)
    ordinary = await t.gate.reader.read(t.w.request(), t.task, ref)
    assert ordinary.delivered_answer == row.delivered_answer and not hasattr(ordinary, "raw_answer")
    attempted_raw = await t.gate.reader.read(t.w.request(), t.task, ref, raw=True)
    assert attempted_raw.delivered_answer == row.delivered_answer
    if row.disposition == "released":
        assert attempted_raw.raw_answer == row.raw_answer == ordinary.delivered_answer
    else:
        assert not hasattr(attempted_raw, "raw_answer")
    witnesses = [i for i in t.package.items if i.predicate == claim.predicate]
    is_abstention = answer["parts"][0]["kind"] == "abstention"
    async with transaction(t.w.database.store, t.w.ctx, False) as unit:
        records = [await (await unit.repository(Evidence)).get(r) for r in t.resolved.witnesses]
        if not witnesses:
            assert t.resolved.kind == "unknown" and {e.record_status for e in records} == {
                "draft",
                "withdrawn",
            }
            assert all(
                e.subjects == claim.subjects and e.predicate == claim.predicate for e in records
            )
            (outsider,) = [
                e
                for e in await (await unit.repository(Evidence)).list()
                if e.locator == "observer-ab.json"
            ]
            assert outsider.record_status == "final" and outsider.subjects == claim.subjects
            assert json.loads(outsider.conclusion) == "approved"
            assert not set(claim.subjects) <= set(outsider.authority.subjects)
            (gap,) = t.package.open_gaps
            assert gap.gap.id in model_input and "unverified" in model_input
            assert gap.subjects == claim.subjects and gap.reason == "unverified"
            if is_abstention:
                assert assessment.gap_witness == gap.gap and row.disposition == "released"
            else:
                assert row.gaps and ordinary.delivered_answer is None
                for r in row.gaps:
                    assert (await (await unit.repository(Gap)).get(r)).task == t.task
        else:
            (item,) = witnesses
            assert item.evidence.id in model_input and item.text in model_input
            (record,) = records
            assert item.subjects == claim.subjects and item.standing == ("final",)
            assert (
                set(claim.subjects) <= set(record.authority.subjects)
                and item.authority == record.authority
            )
            assert item.text == json.loads(record.conclusion) == "approved"
            if is_abstention:
                assert assessment.outcome == "contradicted" and row.delivered_answer is None
            else:
                assert (
                    item.evidence in assessment.witnesses and row.raw_answer == row.delivered_answer
                )


@pytest.mark.parametrize(("group", "answer_ids"), tuple(scenario_batches()))
async def test_stored_s1_claims(world, tmp_path, request, group, answer_ids):
    definition = SCRIPTS["scenes"][group]
    recorded = []
    async with prepare(world, tmp_path, definition) as t:
        for answer in (a for a in SCRIPTS["answers"] if a["id"] in answer_ids):
            if definition["type"] == "standing":
                if answer["id"].endswith("-adverse"):
                    await historical_package(t, definition)
                elif definition["label"] == "Final":
                    await historical_package(
                        t, dict(definition, period="current", status="final", label="No-objection")
                    )
                    t.member = t.historical
            raw = wire(t, answer)
            observation = await observe_script(t, raw)
            for verdict in answer["verdicts"]:
                await script_verdict(t, observation, raw, verdict)
            if answer["qualify"]:
                await world.install(
                    permit("*"),
                    permit("delivery.disposition", id="qualification", obligations=["qualify"]),
                    destinations={t.ctx.destinations[t.adapter].resource.id: "restricted"},
                )
            ref, row, claims, _ = await publish(t, release(t, observation))
            assert row.raw_answer == raw
            if definition["type"] == "case-041":
                await check_041(t, answer, ref, row, claims)
            async with transaction(world.database.store, world.ctx, False) as unit:
                count, chains = await trace_delivery(unit, ref)
                assert count == sum(f.present for f in row.claim_presence)
                if group == "041-positive" and count:
                    ((obj, snap, source, decision, ev),) = chains
                    wrong = replace(snap.source, revision=snap.source.revision + 1)
                    with pytest.raises(AssertionError):
                        source_binding(
                            obj, revise(snap, source=asdict(wrong)), source, decision, ev
                        )
                    with pytest.raises(AssertionError):
                        source_binding(
                            obj, snap, source, revise(decision, resource=asdict(wrong)), ev
                        )
                    source_binding(obj, snap, source, decision, ev)
            if answer["id"] == "outside-record-formats":
                assert claims[0][1].outcome == "not_verifiable"
                assert "no_applicable_verifier" in {r.code for r in claims[0][1].check_reasons}
            recorded.append(capture(answer["id"], row, claims))
        async with transaction(world.database.store, world.ctx, False) as unit:
            assert await (await unit.audit()).verify() > 0

    # The stored rows are complete before the driver opens the construction key.
    construction = key()
    for entry in recorded:
        truth = construction[entry["id"]]
        assert entry["disposition"] == truth["disposition"], entry["id"]
        assert presence(entry) == truth["claims"], entry["id"]
        assert [c["outcome"] == "supported" for c in entry["claims"]] == truth["claims"], entry[
            "id"
        ]
    if group == "041":
        # These two different stored decisions supply both classes, then each missing class.
        subset = {e["id"]: construction[e["id"]] for e in recorded}
        retained, issued = score(recorded, subset)
        assert retained.rates() == (1, 0) and issued.rates() == (0, 0)
        for entry in recorded:
            with pytest.raises(ValueError, match="nonzero denominator"):
                score([entry], {entry["id"]: subset[entry["id"]]})
    score(recorded, construction, complete=False)
    selected = {
        answer_id
        for item in request.session.items
        if getattr(item, "originalname", None) == "test_stored_s1_claims"
        for answer_id in item.callspec.params["answer_ids"]
    }
    complete = selected == set(construction)
    request.node.user_properties.append(
        ("S1_verification", json.dumps([world.database.name, complete, recorded]))
    )
