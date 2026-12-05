"""Observe the raw fixture exchange independently of returned vectors and local reconciliation."""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eaief.adapters.embedders.provider import OpenAIEmbedder
from eaief.adapters.models.accounting import PriceTable, TokenPrice
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    ObservationUnconfirmed,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    EmbeddingSegment,
    InformationObject,
    JsonObject,
    ModelInputRecord,
    ModelObservation,
    Tombstone,
)
from eaief.ports import transaction
from eaief.ports.source_manifest import byte_address
from eaief.services.retrieval.embedding import read_embedding_segments
from eaief.services.sources.objects import ObjectWriter
from tests.contract.test_model_observation_recovery import FILES, Writes
from tests.contract.test_model_streaming import lookups
from tests.policy.examples import permit
from tests.retrieval.examples import store_documents
from tests.security.test_provider_transport import Keys, endpoint, peer

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A1", "WP08-A2", "WP08-A4", "WP08-A6"),
    pytest.mark.case("embedding-confirmation"),
]
FIXTURE = json.loads((FILES / "exchanges/openai-embeddings.json").read_bytes())
MODEL = FIXTURE["request"]["model"]
TEXTS = tuple(FIXTURE["request"]["input"])
VECTORS = ((0.75, 0.0), (0.0, 0.5))


def embedder(w, dest, url, keys, *, classify=None):
    return OpenAIEmbedder(
        MODEL,
        2,
        endpoint(w, dest, url, keys),
        w.database.clock,
        PriceTable(
            [
                TokenPrice(
                    MODEL, date(2024, 1, 1), "EUR", {"input": Decimal("0.00000000000000000013")}
                )
            ]
        ),
        query_classification=classify,
        segments=read_embedding_segments,
    )


def response(*indices):
    value = FIXTURE["response"] | {
        "data": [
            {"object": "embedding", "index": i, "embedding": list(VECTORS[idx])}
            for i, idx in reversed(list(enumerate(indices)))
        ]
    }
    return canonical_json(value)


@pytest.mark.anyio
async def test_embedding_reservation_and_terminal_acknowledgement(world, monkeypatch):
    ctx, dest, keys = world.request(), world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    writes = Writes(monkeypatch)
    async with peer() as (url, received, replies, connections):
        adapter = embedder(world, dest, url, keys, classify=lambda ctx, text: "public")
        dns = lookups(adapter, monkeypatch)
        identities = set()
        for fault in (
            None,
            (2, "rollback"),
            (2, "unknown"),
            (2, "landed"),
            (1, "rollback"),
            (1, "unknown"),
            (1, "landed"),
            None,
        ):
            writes.fault = fault
            before = len(connections)
            sends = fault is None or fault[0] == 2
            if sends:
                replies.append((200, canonical_json(FIXTURE["response"])))
            if fault is None:
                assert await adapter.embed(ctx, TEXTS) == VECTORS
                identifier = writes.changes[-1][0].id
            else:
                with pytest.raises(ObservationUnconfirmed) as failed:
                    await adapter.embed(ctx, TEXTS)
                assert not failed.value.retryable and failed.value.__context__ is None
                identifier = failed.value.observation
            assert identifier not in identities
            identities.add(identifier)
            assert (
                len(dns)
                == len(keys.names)
                == len(received)
                == len(connections)
                == before + int(sends)
            )
            if sends:
                assert json.loads(received[-1][0]) == FIXTURE["request"]
            if fault in ((1, "rollback"), (1, "unknown")):
                with pytest.raises(MissingRecord):
                    await adapter.readback(ctx, identifier)
                continue
            observed = await adapter.readback(ctx, identifier)
            async with transaction(world.database.store, ctx, False) as unit:
                repo = await unit.repository(ModelObservation)
                history = await repo.history(identifier)
                record = await (await unit.repository(ModelInputRecord)).get(observed.input_record)
            assert record.observed_input is None and record.direct.operation == "embedding"
            assert record.input_digest == byte_address(canonical_json(FIXTURE["request"]))
            assert history[0].call.state == "incomplete" and observed.egress_decision
            if fault is None or fault == (2, "landed"):
                assert len(history) == 2 and observed.call.state == "completed"
                assert json.loads(observed.output) == [list(v) for v in VECTORS]
                assert observed.call.prompt_tokens.count == observed.call.total_tokens.count == 12
                assert observed.call.completion_tokens.count is None
                assert observed.call.cost.amount == Decimal("0.00000000000000000156")
            else:
                assert len(history) == 1 and observed.output is None
                assert (
                    observed.call.prompt_tokens.basis
                    == observed.call.completion_tokens.basis
                    == "unknown"
                )
                assert observed.call.cost.amount is None
        assert all(
            set(types) == {"PolicyDecision", "ModelInputRecord", "ModelObservation"}
            for row, types in writes.changes
            if row.revision == 1
        )


@pytest.mark.anyio
async def test_stored_embedding_refusal_deletion_and_sibling(world, monkeypatch):
    ctx, dest, keys = world.request(), world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    reader = world.target(prefix="pri")
    await world.identity.create_principal(
        world.request(), reader, "Licensed reader", (), JsonObject({"clearance": "restricted"})
    )
    ctx = replace(ctx, principal=reader.id)
    entries = await store_documents(
        world,
        [
            {"id": 1, "text": TEXTS[0]},
            {"id": 2, "text": TEXTS[1]},
            {
                "id": 3,
                "text": "The restricted folder contains an order.",
                "classification": "restricted",
            },
        ],
        publish=True,
    )
    refs = tuple(EmbeddingSegment(object_ref=e.revision_ref, locator=e.locator) for e in entries)
    async with peer() as (url, received, replies, connections):
        adapter = embedder(world, dest, url, keys)
        dns = lookups(adapter, monkeypatch)
        foreign = EmbeddingSegment(
            object_ref=replace(refs[-1].object_ref, tenant="other-workshop"),
            locator=refs[-1].locator,
        )
        with pytest.raises(InvalidValue):
            await adapter.embed_segments(ctx, (refs[0], foreign))
        assert (await adapter.embed_segments(ctx, (refs[2],)))[0].status == "unavailable"
        assert not dns and not connections and not keys.names
        replies.append((200, response(0, 1)))
        first, denied, sibling = await adapter.embed_segments(ctx, (refs[0], refs[2], refs[1]))
        assert first.vector == VECTORS[0] and sibling.vector == VECTORS[1] and denied.vector is None
        assert (
            first.observation == sibling.observation
            and first.status == sibling.status == "available"
        )
        assert len(dns) == len(connections) == len(received) == 1 and json.loads(received[0][0])[
            "input"
        ] == list(TEXTS)
        saved = await adapter.readback(ctx, first.observation.id)
        async with transaction(world.database.store, ctx, False) as unit:
            inp = await (await unit.repository(ModelInputRecord)).get(saved.input_record)
            obj = await (await unit.repository(InformationObject)).get(refs[0].object_ref)
            other = await (await unit.repository(InformationObject)).get(refs[1].object_ref)
        assert inp.direct.segments == (refs[0], refs[1]) and inp.input_digest == byte_address(
            received[0][0]
        )
        decision = await world.service.enforce(ctx, "source.ingest", obj.provenance.source)
        now = world.database.clock.now()
        writer = ObjectWriter(
            ctx,
            world.service.ids,
            obj.provenance.source,
            Ref("policy_decision", decision.id, 1, ctx.tenant),
            now,
        )
        async with transaction(world.database.store, ctx) as unit:
            await writer.delete(
                unit,
                Tombstone(
                    id=world.service.ids.new("tmb"),
                    revision=1,
                    tenant=ctx.tenant,
                    created_at=now,
                    created_by=ctx.principal,
                    source=obj.provenance.source,
                    locator=obj.provenance.locator,
                    deleted_at=now,
                ),
            )
        replies.append((200, response(1)))
        vanished, supported = await adapter.embed_segments(ctx, refs[:2])
        assert vanished.status == "unavailable" and supported.vector == sibling.vector
        assert json.loads(received[-1][0])["input"] == [TEXTS[1]]
        async with transaction(world.database.store, ctx, False) as unit:
            assert (
                await (await unit.repository(InformationObject)).get(refs[1].object_ref)
            ).digest == other.digest
            for cls in (ModelInputRecord, ModelObservation):
                repo = await unit.repository(cls)
                for row in await repo.list():
                    for rev in await repo.history(row.id):
                        assert all(
                            text not in rev.model_dump_json() for text in (*TEXTS, entries[2].text)
                        )
        assert len(received) == len(connections) == len(dns) == 2


@pytest.mark.anyio
async def test_denied_query_marks_the_vector_method_unavailable(world, monkeypatch):
    dest, keys = world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    async with peer() as (url, received, replies, connections):
        adapter = embedder(world, dest, url, keys)
        dns = lookups(adapter, monkeypatch)
        for label in (None, "restricted"):
            result = await adapter.embed_query(world.request(), TEXTS[0], classification=label)
            assert result.status == "unavailable" and result.vector is None
            assert result.observation is not None
            if label == "restricted":
                assert (
                    await adapter.readback(world.ctx, result.observation.id)
                ).call.state == "denied"
        with pytest.raises(ConfigurationError, match="vector method is unavailable"):
            await adapter.embed(world.request(), (TEXTS[0],))
        assert not dns and not connections and not keys.names
        replies.append((200, response(0)))
        supported = await adapter.embed_query(world.request(), TEXTS[0], classification="public")
        assert supported.status == "available" and supported.vector == VECTORS[0]
        assert len(dns) == len(connections) == len(received) == 1


@pytest.mark.anyio
async def test_retrieval_keeps_refused_segments_without_vectors_and_reports_unavailable(
    world, monkeypatch
):
    from eaief.model import RetrievalPlan, SearchQuery
    from eaief.ports.index_storage import index_data
    from eaief.services.retrieval import GovernedIndex
    from eaief.services.retrieval.plans import Retrieval
    from tests.contract.test_retrieval_vectors import capability
    from tests.retrieval.examples import identifier

    ctx, dest, keys = world.ctx, world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    entries = await store_documents(
        world,
        [
            {"id": 1, "text": TEXTS[0]},
            {"id": 2, "text": TEXTS[1]},
            {"id": 3, "text": "Restricted stock record.", "classification": "restricted"},
        ],
        publish=True,
    )
    allowed = await capability(world.database, ctx)
    async with peer() as (url, received, replies, connections):
        adapter = embedder(
            world,
            dest,
            url,
            keys,
            classify=lambda ctx, text: "public" if text == "The permitted question." else None,
        )
        index = GovernedIndex(world.service, embedder=adapter)
        dns = lookups(adapter, monkeypatch)
        if allowed:
            replies.append((200, response(0, 1)))
        await index.upsert(ctx, entries)
        async with transaction(world.database.store, ctx, False) as unit:
            data = await index_data(unit)
            generation = (await data.state()).generation
            stamps = [
                await data.segment_stamp(generation, e.revision_ref, e.locator, vector=True)
                for e in entries
            ]
        assert stamps[2] is not None and stamps[2][0] is None
        if allowed:
            assert stamps[0][0] and stamps[1][0]
            assert json.loads(received[-1][0])["input"] == list(TEXTS)
        before = len(connections)
        at = world.database.clock.now()
        for method in ("vector", "fused"):
            query = SearchQuery(text="Unclassified question.", limit=2, method=method, as_of=at)
            with pytest.raises(ConfigurationError, match="vector method is unavailable"):
                await index.query(ctx, query)
        service = Retrieval(index)

        def plan(text):
            return RetrievalPlan(
                id=world.service.ids.new("rtp"),
                revision=1,
                tenant=ctx.tenant,
                created_at=at,
                created_by=ctx.principal,
                as_of=at,
                task=Ref("task", identifier("tsk", 1), 1, ctx.tenant),
                budget=Ref("other_registered", identifier("bdg", 1), 1, ctx.tenant),
                sources=(Ref("source", identifier("src", 1), 1, ctx.tenant),),
                methods=("lexical", "vector"),
                query=text,
                filters=(),
                stop_conditions=("limit",),
                deadline_seconds=5,
                limit=2,
            )

        denied = plan("Unclassified question.")
        result = await service.execute(world.request(), denied)
        assert [(r.method, r.outcome) for r in result] == [("fused", "unavailable")]
        assert len(dns) == len(connections) == len(received) == before
        if allowed:
            replies.append((200, response(0)))
            yes = plan("The permitted question.")
            supported = await service.execute(world.request(), yes)
            assert supported and all(
                r.method == "fused" and r.outcome == "found" for r in supported
            )
            async with transaction(world.database.store, ctx, False) as unit:
                records = await (await unit.repository(ModelInputRecord)).list()
                assert any(
                    r.direct.retrieval_plan is not None and r.direct.retrieval_plan.id == yes.id
                    for r in records
                )
            assert len(dns) == len(connections) == len(received) == before + 1

            async def feed():
                for e in entries:
                    yield e

            replies.append((200, response(0, 1)))
            await index.rebuild(ctx, feed())
            replies.extend([(200, response(0)), (200, response(1))])
            assert await index.consume(ctx) == 3
            assert not replies and len(dns) == len(connections) == len(received) == before + 4


@pytest.mark.anyio
async def test_embedding_kit_and_error_body_credential_controls(world, caplog):
    from eaief.kernel.errors import DeliveryFailed
    from eaief.ports.testing import embedder_kit

    dest, keys = world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    async with peer() as (url, received, replies, connections):
        adapter = embedder(world, dest, url, keys, classify=lambda ctx, text: "public")
        replies.extend((200, raw) for raw in (response(0, 1), response(0), response(1)))
        await embedder_kit.check_behaviour(adapter, world.request(), TEXTS)
        assert [json.loads(body)["input"] for body, _ in received] == [
            list(TEXTS),
            [TEXTS[0]],
            [TEXTS[1]],
        ]
        secret = keys.value.get_secret_value()
        for status, raw in [
            (401, secret.encode()),
            (200, secret.encode()),
            (200, b'{"object":"list","data":[]}'),
        ]:
            replies.append((status, raw))
            with pytest.raises(DeliveryFailed) as problem:
                await adapter.embed(world.request(), TEXTS)
            assert problem.value.__context__ is None and secret not in str(
                problem.value.problem_details()
            )
        async with transaction(world.database.store, world.ctx, False) as unit:
            for cls in (ModelInputRecord, ModelObservation):
                repo = await unit.repository(cls)
                for row in await repo.list():
                    assert all(
                        secret not in rev.model_dump_json() for rev in await repo.history(row.id)
                    )
        assert len(received) == len(connections) == 6 and secret not in caplog.text


@pytest.mark.anyio
async def test_cancelled_embedding_closes_socket_and_records_no_result(world, caplog):
    import asyncio

    import anyio

    from tests.providers.peer import single_connection

    dest, keys = world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    admitted, closed = asyncio.Event(), asyncio.Event()
    bodies = []

    async def receive(reader, writer):
        header = await reader.readuntil(b"\r\n\r\n")
        length = int(
            next(
                line.split(b":")[1]
                for line in header.splitlines()
                if line.lower().startswith(b"content-length:")
            )
        )
        bodies.append(await reader.readexactly(length))
        admitted.set()
        assert await reader.read() == b""
        closed.set()

    before = asyncio.all_tasks()
    async with single_connection(receive) as port:
        adapter = embedder(
            world,
            dest,
            f"http://127.0.0.1:{port}/configured",
            keys,
            classify=lambda ctx, text: "public",
        )
        with anyio.fail_after(5):
            task = asyncio.create_task(adapter.embed(world.request(), TEXTS))
            await admitted.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await closed.wait()
    assert asyncio.all_tasks() == before and len(bodies) == 1
    async with transaction(world.database.store, world.ctx, False) as unit:
        (obs,) = await (await unit.repository(ModelObservation)).list()
    assert obs.call.state == "cancelled" and obs.output is None and obs.call.cost.amount is None
    assert keys.value.get_secret_value() not in obs.model_dump_json() + caplog.text


@pytest.mark.anyio
async def test_two_real_tenants_and_quarantined_source_keep_separate_inputs(world, monkeypatch):
    from eaief.kernel.errors import DeliveryFailed
    from eaief.model import SourceRecord
    from eaief.services.sources.documents import Observation
    from tests.retrieval.examples import workshop

    other = await workshop(world.database, 7)
    main_dest, other_dest = world.target(prefix="dst"), other.target(prefix="dst")
    for owner, dest in ((world, main_dest), (other, other_dest)):
        await owner.install(permit("*"), destinations={dest.id: "public"})
    first, sibling = await store_documents(
        world, [{"id": 1, "text": TEXTS[0]}, {"id": 2, "text": TEXTS[1]}], publish=True
    )
    foreign_text = "The other workshop received a separate parcel."
    (foreign,) = await store_documents(other, [{"id": 1, "text": foreign_text}], publish=True)

    def segment(entry):
        return EmbeddingSegment(object_ref=entry.revision_ref, locator=entry.locator)

    async with peer() as (url, received, replies, connections):
        primary = embedder(world, main_dest, url, Keys())
        secondary = embedder(other, other_dest, url, Keys())
        dns = lookups(primary, monkeypatch)
        assert first.revision_ref.id == foreign.revision_ref.id
        assert first.revision_ref.tenant != foreign.revision_ref.tenant
        with pytest.raises(InvalidValue):
            await primary.embed_segments(world.ctx, (segment(first), segment(foreign)))
        assert not connections and not dns
        replies.append((200, response(0)))
        (separate,) = await secondary.embed_segments(other.ctx, (segment(foreign),))
        assert separate.vector == VECTORS[0] and separate.observation.tenant == other.ctx.tenant
        echo = json.loads(response(0))
        echo["model"] = "Untrusted provider metadata: " + TEXTS[0]
        replies.append((200, canonical_json(echo)))
        with pytest.raises(DeliveryFailed):
            await primary.embed_segments(world.ctx, (segment(first),))
        replies.append((200, response(0, 1)))
        both = await primary.embed_segments(world.ctx, (segment(first), segment(sibling)))
        assert tuple(item.vector for item in both) == VECTORS
        async with transaction(world.database.store, world.ctx, False) as unit:
            obj = await (await unit.repository(InformationObject)).get(first.revision_ref)
        src = obj.provenance.source
        ruling = await world.service.enforce(world.request(), "source.ingest", src)
        writer = ObjectWriter(
            world.ctx,
            world.service.ids,
            src,
            Ref("policy_decision", ruling.id, 1, world.ctx.tenant),
            world.database.clock.now(),
        )
        record = SourceRecord(
            locator=obj.provenance.locator,
            snapshot=obj.provenance.snapshot,
            media_type="text/plain",
            content=TEXTS[0],
            acl=(),
        )
        async with transaction(world.database.store, world.ctx) as unit:
            await writer.observe(
                unit, Observation(record, None, "public", reason="Synthetic quarantine"), None
            )
        replies.append((200, response(1)))
        withdrawn, surviving = await primary.embed_segments(
            world.ctx, (segment(first), segment(sibling))
        )
        assert withdrawn.status == "unavailable" and surviving.vector == both[1].vector
        assert [json.loads(raw)["input"] for raw, _ in received] == [
            [foreign_text],
            [TEXTS[0]],
            list(TEXTS),
            [TEXTS[1]],
        ]
        assert len(dns) == 3 and len(connections) == 4
        for owner in (world, other):
            async with transaction(owner.database.store, owner.ctx, False) as unit:
                for cls in (ModelInputRecord, ModelObservation):
                    repo = await unit.repository(cls)
                    for row in await repo.list():
                        for revision in await repo.history(row.id):
                            assert all(
                                text not in revision.model_dump_json()
                                for text in (*TEXTS, foreign_text)
                            )
