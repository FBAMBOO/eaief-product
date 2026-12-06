"""Inspect actual HTTP connections, reservations, wire digests and post-erasure reproduction."""

import json
from dataclasses import asdict, replace

import pytest
from sqlalchemy import update

from eaief.adapters.storage.schema import context_indexes
from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import BudgetRefused, EAIEFError, InvalidValue, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import (
    JsonObject,
    ModelInputRecord,
    ModelMessage,
    ModelObservation,
    ModelRequest,
    PolicyDecision,
    Reservation,
    TokenUsage,
)
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.ports.source_manifest import byte_address
from eaief.services.budget import BudgetedCalls, BudgetLedger, CallBudget
from eaief.services.context.counting import RemoteCount
from eaief.services.context.render import render_package
from tests.acceptance.test_context_projection import command, service
from tests.catalog.examples import finding
from tests.contract.test_model_observation_recovery import EXCHANGE, MODEL, TEXT, provider, request
from tests.integration.test_budget_ledger import definition, expiry, quantity
from tests.oracles.context_frames import parse
from tests.policy.examples import permit
from tests.requirements.examples import gate, register, requirement, source, spec, workshop
from tests.security.test_provider_transport import Keys, peer
from tests.storage.examples import bind_admin

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08"), pytest.mark.anyio]


@pytest.mark.case("model-before-connection-one-input-and-reproduction")
async def test_preflight_actual_wire_and_reference_only_journal(world, monkeypatch):
    w = world
    cat, gates = await workshop(w)
    context, adapter = await service(w, gates)
    destination = replace(context.destinations[adapter], model=MODEL)
    context.destinations[adapter] = destination
    second = w.target("adapter", "adp")
    second_resource = w.target("other_registered", "dst")
    context.destinations[second] = replace(destination, resource=second_resource)
    await w.install(
        permit("*"),
        destinations={destination.resource.id: "restricted", second_resource.id: "restricted"},
    )
    task = w.target("task", "tsk")
    s = spec(w)
    await register(w, gates, task, s, (requirement(w),))
    body = "The signed workshop record bears reference Violet-041."
    await source(cat, {"finding": finding(s.subjects, body)}, s.subjects)
    cat.later()
    g = gate(w, task)
    await gates.evaluate(w.request(), g)

    async def build(target):
        return await context.project(w.request(), command(w, task, g.stage, target))

    package = await build(adapter)
    ref = context_ref(package)
    other = await build(second)
    async with peer() as (url, received, replies, connections):
        live = provider(w, destination.resource, url, Keys())
        other_live = provider(w, second_resource, url, Keys())
        live.context_inputs = other_live.context_inputs = context

        async def reject(model, t, stage, target, version):
            n = len(connections)
            with pytest.raises(EAIEFError):
                await model.complete_context(w.request(), t, stage, target, version)
            assert len(received) == len(connections) == n

        for t, stage, target, version in (
            (task, g.stage, second, ref),
            (task, g.stage, adapter, context_ref(other)),
            (w.target("task", "tsk"), g.stage, adapter, ref),
            (task, "Another stage", adapter, ref),
            (task, g.stage, adapter, Ref("context", ref.id, ref.revision, "different-tenant")),
            (task, g.stage, adapter, w.target("context", "ctx")),
        ):
            await reject(live, t, stage, target, version)
        await reject(other_live, task, g.stage, second, ref)
        with pytest.raises(InvalidValue):
            await live.complete(w.request(), request(context=asdict(ref)))
        assert connections == []

        # Observe the committed input and incomplete reservation before the endpoint sees the body.
        client = live.transport._http.client
        original = client.resolve

        async def watch(host, port):
            assert not connections
            async with transaction(w.database.store, w.ctx, False) as unit:
                (observation,) = await (await unit.repository(ModelObservation)).list()
                record = await (await unit.repository(ModelInputRecord)).get(
                    observation.input_record
                )
                assert (
                    observation.call.state == "incomplete"
                    and observation.call.prompt_tokens.basis == "unknown"
                )
                assert record.context == ref and record.observed_input is None
            return await original(host, port)

        monkeypatch.setattr(client, "resolve", watch)
        replies.append((200, canonical_json(EXCHANGE["response"])))
        ledger = BudgetLedger(w.service)
        await ledger.configure(w.request(), definition(w, task, "task", 4))
        calls = BudgetedCalls(ledger, {"completion": frozenset({"calls"})})
        chunks = await calls.complete_context(
            w.request(), CallBudget(task, g.stage, (quantity(1),), expiry(w)), live, adapter, ref
        )
        assert chunks[-1].text == TEXT and len(connections) == len(received) == 1
        wire = received[0][0]
        assert json.loads(wire)["messages"] == [
            {"role": "user", "content": render_package(package)}
        ]
        assert [
            r.text for r in parse(json.loads(wire)["messages"][0]["content"]) if r.kind == "item"
        ] == [body]
        async with transaction(w.database.store, w.ctx, False) as unit:
            (record,) = await (await unit.repository(ModelInputRecord)).list()
            (observation,) = await (await unit.repository(ModelObservation)).list()
        assert record.context == ref and record.render_format == package.render_format
        assert (
            record.direct is None
            and record.observed_input is None
            and body not in record.model_dump_json()
        )
        assert record.input_digest == byte_address(wire) and observation.call.state == "completed"
        reproduced = await context.reproduce(w.request(), task, observation.input_record)
        assert (reproduced.state, reproduced.wire) == ("available", wire)
        print(
            f"{w.database.name} raw_connections={len(connections)} journal={record.input_digest} reproduced={reproduced.state}"
        )

        # A second destination has its own admitted revision and its own positive wire.
        replies.append((200, canonical_json(EXCHANGE["response"])))
        assert (
            await other_live.complete_context(
                w.request(), task, g.stage, second, context_ref(other)
            )
        ).text == TEXT
        assert len(connections) == 2
        await w.install(
            permit("*"),
            destinations={destination.resource.id: "public", second_resource.id: "public"},
        )
        await reject(live, task, g.stage, adapter, ref)

        new = await build(adapter)
        monkeypatch.setattr(client, "resolve", original)
        replies.append((200, canonical_json(EXCHANGE["response"])))
        assert (
            await live.complete_context(w.request(), task, g.stage, adapter, context_ref(new))
        ).text == TEXT
        assert len(connections) == 3
        original_prepare = context.prepare_context

        async def invalidate_before_reservation(*args):
            prepared = await original_prepare(*args)
            async with transaction(w.database.store, w.ctx) as unit:
                await (await unit.security()).put(
                    "context-invalidated",
                    digest(asdict(context_ref(new))),
                    JsonObject({"reason": "withdrawn"}),
                )
            return prepared

        with monkeypatch.context() as patch:
            patch.setattr(context, "prepare_context", invalidate_before_reservation)
            await reject(live, task, g.stage, adapter, context_ref(new))
        await reject(live, task, g.stage, adapter, context_ref(new))

        # Exercise the real erasure state independently of the checkpoint-three deletion hook.
        texts = context_indexes["context_item_texts"]
        async with w.database.admin.begin() as conn:
            await bind_admin(conn, w.ctx)
            await conn.execute(
                update(texts)
                .where(
                    texts.c.tenant == ref.tenant,
                    texts.c.identifier == ref.id,
                    texts.c.revision == ref.revision,
                )
                .values(erased=True, body=None)
            )
        erased = await context.reproduce(w.request(), task, observation.input_record)
        assert (erased.state, erased.wire) == ("erased", None)
        await reject(live, task, g.stage, adapter, ref)


@pytest.mark.case("count-egress-and-ledger-before-observation")
async def test_remote_count_must_have_egress_and_durable_budget(world):
    w = world
    task = w.target("task", "tsk")
    resource = w.target("other_registered", "dst")
    await w.install(permit("*"), destinations={resource.id: "public"})
    ledger = BudgetLedger(w.service)
    limits = definition(w, task, "task", 2)
    await ledger.configure(w.request(), limits)
    ready = await w.service.enforce(
        w.request(), "egress.model", resource, attributes=JsonObject({"classification": "public"})
    )
    entries = []

    async def measure(ctx, req):
        async with transaction(w.database.store, ctx, False) as unit:
            holds = await (await unit.repository(Reservation)).list()
            assert any(h.state == "reserved" for h in holds)
            permits = await (await unit.repository(PolicyDecision)).list()
            assert any(
                p.resource == resource and p.action == "egress.model" and p.effect == "permit"
                for p in permits
            )
        entries.append(req.messages[0].content)
        return TokenUsage(basis="actual", count=1)

    def bounds(ctx, target, stage, request):
        return CallBudget(target, stage, (quantity(1),), expiry(w))

    port = RemoteCount(measure, ledger, frozenset({"calls"}), bounds)
    meter = port.for_build(task, "Read", resource, ready.policy_epoch)

    def req(level):
        return ModelRequest(
            model="Counter",
            classification=level,
            messages=(ModelMessage(role="user", content="Synthetic phrase"),),
        )

    with pytest.raises(PolicyDenied):
        await meter(w.request(), req("restricted"))
    assert entries == []
    assert (await meter(w.request(), req("public"))).count == 1
    with pytest.raises(BudgetRefused):
        await meter(w.request(), req("public"))
    assert entries == ["Synthetic phrase"]
