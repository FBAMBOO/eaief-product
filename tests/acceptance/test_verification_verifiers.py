"""Conditions, governed model calls and replayable exact calculations from stored inputs."""

import json
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import asdict

import pytest

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import JsonObject, NumericRule, RecordFormat, StrategyVersion
from eaief.ports import transaction
from eaief.services.budget import BudgetedCalls, BudgetLedger, CallBudget
from eaief.services.registry import Definition, TypeKey, TypeRegistry
from eaief.services.verification import EntailmentModel, Formats, FormatVersion, InstalledVerifier
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.contract.test_model_observation_recovery import EXCHANGE, provider
from tests.integration.test_budget_ledger import definition, expiry, quantity
from tests.oracles.verification_delivery import check_certificate, replay_certificate
from tests.policy.examples import permit
from tests.security.test_provider_transport import Keys, peer

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("governed-claim-verifiers"),
]


async def numeric_type(w, catalogue):
    catalogue.key = TypeKey(tenant=w.ctx.tenant, name="workshop.measurement", version="1.0")
    catalogue.binding = type(catalogue.binding).model_validate_json(
        canonical_json(
            catalogue.binding.model_dump(mode="json")
            | {"type_key": catalogue.key.model_dump(mode="json")}
        )
    )
    fields = {
        "subjects": {"type": "array"},
        "predicate": {"type": "string"},
        "status": {"type": "string"},
        "conclusion": {
            "type": "object",
            "properties": {
                "first": {"type": "string"},
                "second": {"type": "number"},
                "unit": {"type": "string"},
            },
        },
    }
    await TypeRegistry(w.service).register(
        w.request(),
        catalogue.key,
        Definition(
            payload_schema=JsonObject(
                {"type": "object", "properties": fields, "required": list(fields)}
            )
        ),
    )


async def test_numeric_operands_rounding_units_and_certificate(world):
    w = world
    t = await scene(
        w, value={"first": "2.45", "second": 0.1, "unit": "metre"}, configure_type=numeric_type
    )
    f = t.verify.formats[0]
    async with transaction(w.database.store, w.ctx, False) as unit:
        original = await Formats.read(unit, f.name, f.version, f.digest)
    rule = NumericRule(
        operations=("sum", "quotient"),
        operands=("/record/conclusion/first", "/record/conclusion/second"),
        unit="/record/conclusion/unit",
        rounding="half_even",
        places=1,
        tolerance="0",
    )
    config = original.model_dump(mode="json") | {
        "numeric": rule.model_dump(mode="json"),
        "version": "2",
    }
    registry = Formats(w.service)
    for wrong in ("/record/conclusion/missing", "/record/status", "/record/conclusion/second"):
        bad = (
            RecordFormat.model_validate_json(
                canonical_json(config | {"numeric": config["numeric"] | {"unit": wrong}})
            )
            if wrong != "/record/conclusion/second"
            else None
        )
        with pytest.raises(InvalidValue):
            if bad is None:
                RecordFormat.model_validate_json(
                    canonical_json(config | {"numeric": config["numeric"] | {"unit": wrong}})
                )
            else:
                await registry.register(w.request(), bad)
    fmt = RecordFormat.model_validate_json(canonical_json(config))
    t.verify.formats = (
        FormatVersion(fmt.name, fmt.version, await registry.register(w.request(), fmt)),
    )
    t.verify.verifiers += (
        InstalledVerifier.load(
            StrategyVersion(name="numeric-recomputation", version="1"),
            frozenset({"numeric"}),
            needs_format=True,
            timeout=2,
        ),
    )
    ev = asdict(t.package.items[0].evidence)
    operands = [{"evidence": ev, "pointer": p} for p in ("/conclusion/first", "/conclusion/second")]

    def figure(**overrides):
        fields = {
            "value": "2.6",
            "operation": "sum",
            "unit": "metre",
            "operands": operands,
        } | overrides
        return part(t, kind="numeric", **fields)

    text = raw(
        figure(),
        figure(value="2.599999999"),
        figure(unit="foot"),
        figure(operation="unregistered"),
        figure(operands=[{"evidence": ev, "pointer": "/conclusion/missing"}]),
    )
    obs = await observe(w, t.ctx, t.adapter, t.package, text)
    _, row, rows, certs = await publish(t, release(t, obs))
    assert row.disposition == "withheld" and row.raw_answer == text
    assert [a.outcome for _, a in rows] == [
        "supported",
        "contradicted",
        "not_verifiable",
        "not_verifiable",
        "unsupported",
    ]
    assert [r.code for r in rows[2][1].check_reasons] == ["unit_mismatch"]
    mismatch = next(
        x
        for x in certs
        if x[0].method.name == "numeric-recomputation" and x[1].detail == "contradicted"
    )
    cert, result, proc = mismatch
    assert cert.replay_inputs.unpack()["inputs"]["trace"]["exact"] == "51/20"
    assert cert.replay_inputs.unpack()["inputs"]["trace"]["recomputed"] == "13/5"
    broken = cert.replay_inputs.unpack()
    broken["inputs"]["trace"]["recomputed"] = "3"
    forged = type(cert).model_validate_json(
        canonical_json(cert.model_dump(mode="json", exclude={"digest"}) | {"replay_inputs": broken})
    )
    with pytest.raises(AssertionError):
        check_certificate(forged, result, proc)
    assert check_certificate(cert, result, proc) == "contradicted"
    broken["inputs"]["trace"]["recomputed"] = "unavailable"
    broken["inputs"]["outcome"] = "not_verifiable"
    forged = type(cert).model_validate_json(
        canonical_json(cert.model_dump(mode="json", exclude={"digest"}) | {"replay_inputs": broken})
    )
    with pytest.raises(AssertionError):
        replay_certificate(forged)
    assert replay_certificate(cert) == "contradicted"

    # A missing operand and a mismatched unit have different outcomes. Changing
    # the claimed outcome and its explanation together cannot change the inputs.
    for observed, wrong, reported_reason in (
        ("unsupported", "not_verifiable", "unit_mismatch"),
        ("not_verifiable", "unsupported", "operand_unavailable"),
    ):
        sample = next(
            c
            for c, r, _ in certs
            if c.method.name == "numeric-recomputation" and r.detail == observed
        )
        envelope = sample.replay_inputs.unpack()
        envelope["inputs"]["outcome"] = wrong
        envelope["inputs"]["reasons"] = [{"check": "support", "code": reported_reason}]
        changed = type(sample).model_validate_json(
            canonical_json(
                sample.model_dump(mode="json", exclude={"digest"}) | {"replay_inputs": envelope}
            )
        )
        with pytest.raises(AssertionError):
            replay_certificate(changed)
        assert replay_certificate(sample) == observed


@asynccontextmanager
async def entailment_model(w):
    t = await scene(w, value="The seal was intact.")
    ledger = BudgetLedger(w.service)
    await ledger.configure(w.request(), definition(w, t.task, "task", 12))
    calls = BudgetedCalls(ledger, {"completion": frozenset({"calls"})})
    t.bound = 1

    def budget(ctx, task, stage):
        return CallBudget(task, stage, (quantity(t.bound),), expiry(w))

    t.verify.verifiers += (
        InstalledVerifier.load(
            StrategyVersion(name="citation-entailment", version="1"),
            frozenset({"entailment"}),
            needs_format=True,
            timeout=20,
        ),
    )
    async with peer() as (url, received, replies, connections):
        dest = t.ctx.destinations[t.adapter].resource
        verifier = provider(w, dest, url, Keys())
        verifier.context_inputs = t.ctx
        t.verify.entailment = EntailmentModel(t.ctx, calls, verifier, t.adapter, budget)
        yield t, dest, received, replies, connections


def verdict_reply(verdict):
    reply = deepcopy(EXCHANGE["response"])
    reply["choices"][0]["message"]["content"] = json.dumps(
        {"verdict": verdict}, separators=(",", ":")
    )
    return 200, canonical_json(reply)


async def test_entailment_verdicts_are_bound_to_the_observed_spans(world):
    w = world
    async with entailment_model(w) as (t, _, received, replies, connections):
        statements = [
            "The seal was intact.",
            "The seal failed.",
            "The seal has a maker.",
            "The seal was certified.",
        ]
        claims = [part(t, value=v, kind="entailment") for v in statements]
        text = raw(*claims)
        obs = await observe(w, t.ctx, t.adapter, t.package, text)
        replies.extend(
            verdict_reply(v) for v in ("supports", "does not support", "cannot tell", "perhaps")
        )
        _, row, rows, _ = await publish(t, release(t, obs))
        assert [(c.proposition.value, a.outcome) for c, a in rows] == list(
            zip(
                statements,
                ["supported", "unsupported", "not_verifiable", "not_verifiable"],
                strict=True,
            )
        )
        assert row.disposition == "withheld" and row.raw_answer == text
        assert len(received) == len(connections) == 4
        requested = [json.loads(data)["messages"][0]["content"] for data, _ in received]
        for statement, wire in zip(statements, requested, strict=True):
            assert "⟦claim untrusted pinned⟧" in wire and "⟦item untrusted pinned⟧" in wire
            assert statement in wire and "The seal was intact." in wire


async def test_entailment_reproduction_and_governed_admission(world):
    w = world
    async with entailment_model(w) as (t, dest, received, replies, connections):
        text = raw(part(t, value="The seal was intact.", kind="entailment"))
        obs = await observe(w, t.ctx, t.adapter, t.package, text)
        replies.append(verdict_reply("supports"))
        _, row, rows, certs = await publish(t, release(t, obs))
        assert row.disposition == "released" and row.raw_answer == row.delivered_answer == text
        assert rows[0][1].outcome == "supported" and len(received) == len(connections) == 1
        supporting = next(
            c
            for c, r, _ in certs
            if c.method.name == "citation-entailment" and r.detail == "supported"
        )
        facts = supporting.replay_inputs.unpack()["inputs"]["trace"]
        governed_obs = next(r for r in supporting.premises if r.id == facts["observation"]["id"])
        async with t.ctx.inspector.for_assessment(w.request(), t.task, governed_obs) as (_, src):
            inp = src.model_input
            assert (
                inp.context == row.context
                and inp.input_digest == facts["input_digest"]
                and src.observation.output == '{"verdict":"supports"}'
            )
        assert (
            await t.ctx.reproduce(w.request(), t.task, src.observation.input_record)
        ).wire == received[0][0]

        t.bound = 40
        _, held, rows, _ = await publish(t, release(t, obs))
        assert held.disposition == "withheld" and rows[0][1].outcome == "not_verifiable"
        assert "verification_budget_refused" in {r.code for r in rows[0][1].check_reasons}
        assert len(received) == len(connections) == 1
        t.bound = 1
        await w.install(
            permit("*"),
            {"id": "deny-verification-egress", "effect": "forbid", "action": "egress.model"},
            destinations={dest.id: "restricted"},
        )
        _, held, rows, _ = await publish(t, release(t, obs))
        assert held.disposition == "withheld" and rows[0][1].outcome == "not_verifiable"
        assert "verification_egress_or_access_refused" in {r.code for r in rows[0][1].check_reasons}
        assert len(received) == len(connections) == 1
