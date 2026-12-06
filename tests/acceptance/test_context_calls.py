"""Inspect actual HTTP connections, reservations, wire digests and post-erasure reproduction."""

import json
from dataclasses import asdict, replace

import pytest
from sqlalchemy import update

from eaief.adapters.models.retries import RetryPolicy
from eaief.adapters.storage.schema import context_indexes
from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import (
    BudgetRefused,
    InvalidValue,
    MissingRecord,
    ObservationUnconfirmed,
    PolicyDenied,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    EmbeddingSegment,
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
from tests.contract.test_embedding_observation_recovery import TEXTS as EMBEDDING_TEXTS
from tests.contract.test_embedding_observation_recovery import VECTORS, embedder, response
from tests.contract.test_model_observation_recovery import (
    EXCHANGE,
    MODEL,
    TEXT,
    Writes,
    provider,
    request,
)
from tests.integration.test_budget_ledger import definition, expiry, figures, quantity
from tests.oracles.context_frames import parse
from tests.policy.examples import permit
from tests.requirements.examples import gate, register, requirement, source, spec, workshop
from tests.retrieval.examples import store_documents
from tests.security.test_provider_transport import Keys, peer
from tests.storage.examples import bind_admin

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08"), pytest.mark.anyio]


async def stored_counts(w):
    async with transaction(w.database.store, w.ctx, False) as unit:
        return [
            len(await (await unit.repository(kind)).list())
            for kind in (ModelObservation, ModelInputRecord, Reservation)
        ]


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

        async def reject(
            model, t, stage, target, version, error_type, reason, *, budgeted=False, ctx=None
        ):
            n = len(connections)
            before = await stored_counts(w)
            caller = w.request(ctx)
            resolutions = []

            async def forbidden_resolution(host, port):
                resolutions.append((host, port))
                pytest.fail("A rejected context reached name resolution.")

            with monkeypatch.context() as patch:
                patch.setattr(model.transport._http.client, "resolve", forbidden_resolution)
                with pytest.raises(error_type) as refused:
                    if budgeted:
                        await calls.complete_context(caller, cover, model, target, version)
                    else:
                        await model.complete_context(caller, t, stage, target, version)
            assert type(refused.value) is error_type and str(refused.value) == reason
            assert not resolutions and len(received) == len(connections) == n
            assert await stored_counts(w) == before

        for t, stage, target, version, error_type, reason in (
            (
                task,
                g.stage,
                second,
                ref,
                MissingRecord,
                "Context unavailable for this destination.",
            ),
            (
                task,
                g.stage,
                adapter,
                context_ref(other),
                PolicyDenied,
                "The package was built for a different destination.",
            ),
            (
                w.target("task", "tsk"),
                g.stage,
                adapter,
                ref,
                PolicyDenied,
                "The package was built for a different task.",
            ),
            (
                task,
                "Another stage",
                adapter,
                ref,
                PolicyDenied,
                "The package was built for a different stage.",
            ),
            (
                task,
                g.stage,
                adapter,
                Ref("context", ref.id, ref.revision, "different-tenant"),
                MissingRecord,
                "Context unavailable for this destination.",
            ),
            (
                task,
                g.stage,
                adapter,
                w.target("context", "ctx"),
                MissingRecord,
                "Context unavailable.",
            ),
        ):
            await reject(live, t, stage, target, version, error_type, reason)
        await reject(
            other_live,
            task,
            g.stage,
            second,
            ref,
            PolicyDenied,
            "The package was built for a different destination.",
        )
        await reject(
            live,
            task,
            g.stage,
            adapter,
            ref,
            PolicyDenied,
            "The package was built for a different purpose.",
            ctx=replace(w.ctx, purpose="Independent verification"),
        )
        with pytest.raises(
            InvalidValue, match=r"^Redeem a stored package at the context completion entry point\.$"
        ):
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
                (hold,) = await (await unit.repository(Reservation)).list()
                assert (hold.state, hold.amount) == ("reserved", 1)
                assert record.context == ref and record.observed_input is None
            return await original(host, port)

        replies.append((200, canonical_json(EXCHANGE["response"])))
        ledger = BudgetLedger(w.service)
        limit = definition(w, task, "task", 4)
        await ledger.configure(w.request(), limit)
        calls = BudgetedCalls(ledger, {"completion": frozenset({"calls"})})
        cover = CallBudget(task, g.stage, (quantity(1),), expiry(w))
        with monkeypatch.context() as patch:
            patch.setattr(client, "resolve", watch)
            chunks = await calls.complete_context(w.request(), cover, live, adapter, ref)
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
            permit("*", id="same-egress-new-revision"),
            destinations={destination.resource.id: "restricted", second_resource.id: "restricted"},
        )
        permit_now = await w.service.enforce(
            w.request(),
            "egress.model",
            destination.resource,
            attributes=JsonObject({"classification": package.classification}),
        )
        assert permit_now.effect == "permit" and permit_now.policy_epoch != package.policy_revision
        await reject(
            live,
            task,
            g.stage,
            adapter,
            ref,
            PolicyDenied,
            "The package was built under an earlier policy revision.",
            budgeted=True,
        )

        new = await build(adapter)
        assert new.policy_revision == permit_now.policy_epoch and context_ref(new) != ref
        replies.append((200, canonical_json(EXCHANGE["response"])))
        delivered = await calls.complete_context(
            w.request(), cover, live, adapter, context_ref(new)
        )
        assert delivered[-1].text == TEXT and len(connections) == 3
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
        await reject(
            live,
            task,
            g.stage,
            adapter,
            ref,
            MissingRecord,
            "The package contains erased evidence.",
        )


@pytest.mark.case("reservation-time-refusal-and-real-commit-uncertainty")
async def test_context_reservation_refusal_and_readback(world, monkeypatch):
    w = world
    catalog, gates = await workshop(w)
    context, adapter = await service(w, gates)
    destination = replace(context.destinations[adapter], model=MODEL)
    context.destinations[adapter] = destination
    task = w.target("task", "tsk")
    specification = spec(w)
    await register(w, gates, task, specification, (requirement(w),))
    await source(
        catalog,
        {"finding": finding(specification.subjects, "The workshop is open.")},
        specification.subjects,
    )
    catalog.later()
    g = gate(w, task)
    assert (await gates.evaluate(w.request(), g)).decision == "ready"

    async def build():
        return context_ref(await context.project(w.request(), command(w, task, g.stage, adapter)))

    async def invalidate(reference):
        async with transaction(w.database.store, w.ctx) as unit:
            await (await unit.security()).put(
                "context-invalidated",
                digest(asdict(reference)),
                JsonObject({"reason": "withdrawn"}),
            )

    ref = await build()
    ledger = BudgetLedger(w.service)
    limit = definition(w, task, "task", 4)
    await ledger.configure(w.request(), limit)
    calls = BudgetedCalls(ledger, {"completion": frozenset({"calls"})})
    cover = CallBudget(task, g.stage, (quantity(1),), expiry(w))
    async with peer() as (url, received, replies, connections):
        live = provider(w, destination.resource, url, Keys())
        live.context_inputs = context
        dns = []
        resolve = live.transport._http.client.resolve

        async def trace(host, port):
            dns.append(host)
            return await resolve(host, port)

        monkeypatch.setattr(live.transport._http.client, "resolve", trace)
        original_prepare = context.prepare_context
        allocated = []
        allocate = live.ids.new

        def capture(prefix):
            identifier = allocate(prefix)
            if prefix == "obs":
                allocated.append(identifier)
            return identifier

        async def invalidate_before_reservation(*args):
            prepared = await original_prepare(*args)
            await invalidate(ref)
            return prepared

        with monkeypatch.context() as patch:
            patch.setattr(live.ids, "new", capture)
            patch.setattr(context, "prepare_context", invalidate_before_reservation)
            with pytest.raises(PolicyDenied) as rejected:
                await calls.complete_context(w.request(), cover, live, adapter, ref)
        assert type(rejected.value) is PolicyDenied
        assert (
            str(rejected.value)
            == "Context verification failed before reservation. The model call was not made."
        )
        (unsent,) = allocated
        with pytest.raises(MissingRecord, match=r"^Model call unavailable\.$"):
            await live.readback(w.request(), unsent)
        with pytest.raises(MissingRecord, match=r"^The package is invalidated\.$"):
            await calls.complete_context(w.request(), cover, live, adapter, ref)
        assert not received and not connections and not dns
        assert await stored_counts(w) == [0, 0, 0]
        assert await figures(ledger, w, limit) == (0, 0, False)

        await w.install(
            permit("*", id="renewed-permit"), destinations={destination.resource.id: "restricted"}
        )
        latest = await build()
        assert latest != ref
        positive = w.request()
        replies.append((200, canonical_json(EXCHANGE["response"])))
        result = await calls.complete_context(positive, cover, live, adapter, latest)
        assert result[-1].text == TEXT and len(received) == len(connections) == len(dns) == 1
        assert await figures(ledger, w, limit) == (0, 1, False)
        assert await stored_counts(w) == [1, 1, 1]
        with pytest.raises(StorageConflict, match="already has a durable reservation"):
            await calls.complete_context(positive, cover, live, adapter, latest)
        with pytest.raises(BudgetRefused) as refused:
            await calls.complete_context(
                w.request(), replace(cover, bounds=(quantity(4),)), live, adapter, latest
            )
        assert (refused.value.level, refused.value.dimension) == ("task", "calls")
        assert len(connections) == len(dns) == 1 and await stored_counts(w) == [1, 1, 1]
        assert await figures(ledger, w, limit) == (0, 1, False)

        # A lost acknowledgement after an actual commit leaves a recoverable identity.
        with monkeypatch.context() as patch:
            writes = Writes(patch)
            writes.fault = (1, "landed")
            with pytest.raises(ObservationUnconfirmed) as uncertain:
                await calls.complete_context(w.request(), cover, live, adapter, latest)
        landed = await live.readback(w.request(), uncertain.value.observation)
        assert landed.call.state == "incomplete" and len(connections) == len(dns) == 1
        assert await stored_counts(w) == [2, 2, 2]
        assert await figures(ledger, w, limit) == (1, 1, False)

        # Once the first request reached the endpoint, a refused retry cannot be labelled unsent.
        async def between_attempts(delay):
            await invalidate(latest)

        live.transport.retries = RetryPolicy(1, 0.01, 0.01, sleep=between_attempts)
        replies.append((503, b"Temporarily unavailable"))
        with pytest.raises(ObservationUnconfirmed) as started:
            await calls.complete_context(w.request(), cover, live, adapter, latest)
        prior = await live.readback(w.request(), started.value.observation)
        assert (
            prior.call.state == "incomplete" and len(connections) == len(received) == len(dns) == 2
        )
        assert await stored_counts(w) == [3, 3, 3]
        assert await figures(ledger, w, limit) == (2, 1, False)


@pytest.mark.case("wp08-embedding-reservation-verifier-control")
async def test_embedding_verification_preserves_wp08_delivery(world, monkeypatch):
    w = world
    destination = w.target(prefix="dst")
    await w.install(permit("*"), destinations={destination.id: "public"})
    (entry,) = await store_documents(w, [{"id": 1, "text": EMBEDDING_TEXTS[0]}], publish=True)
    refs = (EmbeddingSegment(object_ref=entry.revision_ref, locator=entry.locator),)
    async with peer() as (url, received, replies, connections):
        model = embedder(w, destination, url, Keys())
        read = model.segments
        reads = []

        async def changed(unit, ctx, segments):
            values = await read(unit, ctx, segments)
            reads.append(values)
            return values if len(reads) == 1 else (None,)

        with monkeypatch.context() as patch:
            patch.setattr(model, "segments", changed)
            with pytest.raises(ObservationUnconfirmed) as previous:
                await model.embed_segments(w.request(), refs)
        assert len(reads) == 2 and reads[0] == reads[1]
        with pytest.raises(MissingRecord, match=r"^Model call unavailable\.$"):
            await model.readback(w.request(), previous.value.observation)
        assert not received and not connections and await stored_counts(w) == [0, 0, 0]
        replies.append((200, response(0)))
        (permitted,) = await model.embed_segments(w.request(), refs)
        assert permitted.status == "available" and permitted.vector == VECTORS[0]
        assert json.loads(received[0][0])["input"] == [EMBEDDING_TEXTS[0]] and len(connections) == 1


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
