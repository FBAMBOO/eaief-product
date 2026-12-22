"""Exercise native transaction ambiguity at the actual public completion boundary."""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eaief.adapters.models.accounting import PriceTable, TokenPrice
from eaief.adapters.models.completion import OpenAIProvider
from eaief.adapters.storage import SQLUnit
from eaief.adapters.storage.records import RevisionRepository, wire
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import (
    CommitOutcomeUnknown,
    InvalidValue,
    MissingRecord,
    ObservationUnconfirmed,
    PolicyDenied,
    StorageError,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    JsonObject,
    ModelInputRecord,
    ModelObservation,
    ModelRequest,
    ObservationCost,
    PolicyDecision,
    TokenUsage,
)
from eaief.ports import transaction
from eaief.ports.testing import model_provider_kit
from tests.policy.examples import permit
from tests.providers.invocations import assert_invoked, invocations
from tests.providers.peer import single_connection
from tests.security.test_provider_transport import Keys, endpoint, peer

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A2", "WP08-A3", "WP08-A4", "WP08-A6"),
    pytest.mark.case("observation-recovery"),
]
FILES = Path(__file__).resolve().parents[1] / "providers"
EXCHANGE = json.loads((FILES / "exchanges/openai-chat.json").read_bytes())
MODEL = EXCHANGE["request"]["model"]
TEXT = EXCHANGE["response"]["choices"][0]["message"]["content"]


def request(**overrides):
    return ModelRequest.model_validate_json(
        json.dumps(EXCHANGE["request"] | {"classification": "public"} | overrides)
    )


def provider(w, dest, url, keys):
    prices = PriceTable(
        [
            TokenPrice(
                MODEL,
                date(2024, 1, 1),
                "EUR",
                {"input": Decimal("0.00000000000000000013"), "output": Decimal("0.002")},
            )
        ]
    )
    return OpenAIProvider(MODEL, endpoint(w, dest, url, keys), w.database.clock, prices)


class Writes:
    """Tag only the transaction that stages this revision, leaving every other commit untouched."""

    def __init__(self, monkeypatch):
        self.fault = None
        self.changes = []
        stages = {}
        app = RevisionRepository.append
        save = SQLUnit.commit

        async def append(repo, row, expected):
            await app(repo, row, expected)
            if isinstance(row, (PolicyDecision, ModelInputRecord, ModelObservation)):
                stages.setdefault(id(repo.scope), []).append(row)

        async def commit(unit):
            rows = stages.pop(id(unit.scope), [])
            observations = [x for x in rows if isinstance(x, ModelObservation)]
            if observations:
                assert len(observations) == 1
                row = observations[0]
                self.changes.append((row, tuple(type(x).__name__ for x in rows)))
                if self.fault is not None and self.fault[0] == row.revision:
                    how = self.fault[1]
                    if how == "landed":
                        await save(unit)
                    else:
                        await unit.rollback()
                    if how == "rollback":
                        raise StorageError("Synthetic rollback.")
                    raise CommitOutcomeUnknown("Synthetic missing acknowledgement.")
            await save(unit)

        monkeypatch.setattr(RevisionRepository, "append", append)
        monkeypatch.setattr(SQLUnit, "commit", commit)


def test_historical_observation_retains_canonical_bytes_and_digest():
    original = (FILES / "stored-model-observation-v4.json").read_bytes()
    old = ModelObservation.model_validate_json(original)
    assert old.output is None and old.call is None and wire(old) == original
    assert old.digest == json.loads(original)["digest"]


@pytest.mark.anyio
async def test_confirmed_observation_gates_completion_and_readback(world, monkeypatch):
    w = world
    dest = w.target(prefix="dst")
    keys = Keys()
    await w.install(permit("*"), destinations={dest.id: "public"})
    writes = Writes(monkeypatch)
    raw = canonical_json(EXCHANGE["response"])
    async with peer() as (url, received, replies, connections):
        model = provider(w, dest, url, keys)
        resolver = model.transport._http.client.resolve
        lookups = []

        async def trace(host, port):
            lookups.append((host, port))
            return await resolver(host, port)

        monkeypatch.setattr(model.transport._http.client, "resolve", trace)
        identities = set()
        ctx = w.request()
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
            before = len(received)
            sends = fault is None or fault[0] == 2
            if sends:
                replies.append((200, raw))
            if fault is None:
                result = await model.complete(ctx, request())
                assert result.final and result.text == TEXT and result.trust == "untrusted"
                assert result.request_id == ctx.request_id and result.observation.revision == 2
                identifier = result.observation.id
            else:
                with pytest.raises(ObservationUnconfirmed) as denied:
                    await model.complete(ctx, request())
                problem = denied.value.problem_details()
                assert problem["type"] == "urn:eaief:problem:observation-unconfirmed"
                assert problem["retryable"] is False and denied.value.retryable is False
                identifier = problem["observation"]
                assert TEXT not in str(problem) and denied.value.__context__ is None
            assert identifier not in identities
            identities.add(identifier)
            assert (
                len(received)
                == len(connections)
                == len(lookups)
                == len(keys.names)
                == before + int(sends)
            )
            if sends:
                assert json.loads(received[-1][0]) == EXCHANGE["request"]
            assert not replies
            persisted = fault is None or fault[0] == 2 or fault == (1, "landed")
            if not persisted:
                assert not await invocations(w, identifier)
                with pytest.raises(MissingRecord):
                    await model.readback(ctx, identifier)
                continue
            await assert_invoked(w, identifier)
            observed = await model.readback(ctx, identifier)
            assert observed.egress_decision is not None and observed.call.classification == "public"
            async with transaction(w.database.store, ctx, False) as unit:
                history = await (await unit.repository(ModelObservation)).history(identifier)
                saved = await (await unit.repository(ModelInputRecord)).get(observed.input_record)
            assert (
                saved.direct.operation == "completion"
                and saved.observed_input == received[-1][0].decode()
            )
            assert history[0].call.state == "incomplete" and history[0].output is None
            durable_result = fault is None or fault == (2, "landed")
            assert [v.revision for v in history] == ([1, 2] if durable_result else [1])
            if durable_result:
                assert observed.call.state == "completed" and observed.output == TEXT
                assert observed.call.reported_model == EXCHANGE["response"]["model"]
                assert (
                    observed.call.prompt_tokens.count == 10
                    and observed.call.completion_tokens.count == 3
                )
                assert observed.call.cost.basis == "actual" and observed.call.cost.currency == "EUR"
                assert observed.call.cost.amount == Decimal("0.00600000000000000130")
                expected = {
                    "prompt": TokenUsage(basis="actual", count=10),
                    "completion": TokenUsage(basis="actual", count=3),
                    "cost": ObservationCost(
                        basis="actual",
                        amount=Decimal("0.00600000000000000130"),
                        currency="EUR",
                        effective=date(2024, 1, 1),
                    ),
                }
                model_provider_kit.check_accounting(observed, **expected)
                wrong = ObservationCost(
                    basis="actual", amount=Decimal(0), currency="EUR", effective=date(2024, 1, 1)
                )
                with pytest.raises(InvalidValue, match="accounting"):
                    model_provider_kit.check_accounting(observed, **(expected | {"cost": wrong}))
                assert len(observed.call.attempts) == 1 and observed.call.finish_reason == "stop"
            else:
                assert observed.call.state == "incomplete" and observed.output is None
                for usage in (observed.call.prompt_tokens, observed.call.completion_tokens):
                    assert usage.basis == "unknown" and usage.count is None
                assert observed.call.cost.basis == "unknown" and observed.call.cost.amount is None
            assert len(received) == len(connections) == len(lookups) == before + int(sends)
        assert len(identities) == 8
        assert all(
            set(group) == {"PolicyDecision", "ModelInputRecord", "ModelObservation"}
            for row, group in writes.changes
            if row.revision == 1
        )
        assert all(
            group == ("ModelObservation",) for row, group in writes.changes if row.revision == 2
        )
        async with transaction(w.database.store, w.ctx, False) as unit:
            assert await (await unit.repository(ModelObservation)).count() == 6
            assert await (await unit.repository(ModelInputRecord)).count() == 6
        with pytest.raises(MissingRecord):
            await model.readback(replace(w.ctx, tenant="other-workshop"), identifier)
        await w.install(permit("egress.*"), destinations={dest.id: "public"})
        with pytest.raises(PolicyDenied):
            await model.readback(w.ctx, identifier)
        with pytest.raises(InvalidValue):
            await model.complete(
                w.request(), request(model="unsupported-configured-model", stream=True)
            )
        assert len(received) == 5


@pytest.mark.anyio
async def test_effective_denial_has_one_terminal_identity_and_no_transport(world):
    w = world
    dest = w.target(prefix="dst")
    keys = Keys()
    await w.install(permit("*"), destinations={dest.id: "public"})
    async with peer() as (url, received, replies, connections):
        model = provider(w, dest, url, keys)
        for classification in (None, "outside-the-lattice", "confidential"):
            with pytest.raises(PolicyDenied) as problem:
                await model.complete(w.request(), request(classification=classification))
            async with transaction(w.database.store, w.ctx, False) as unit:
                rows = await (await unit.repository(ModelObservation)).list()
            row = next(row for row in rows if row.egress_decision.id == problem.value.decision)
            assert not await invocations(w, row.id)
            assert row.revision == 1 and row.call.state == "denied" and row.output is None
            assert not row.call.attempts and row.call.cost.amount is None
        assert not received and not connections and not keys.names
        replies.append((200, canonical_json(EXCHANGE["response"])))
        result = await model.complete(w.request(), request())
        assert result.text == TEXT
        await assert_invoked(w, result.observation.id)
        assert len(received) == len(connections) == 1


@pytest.mark.anyio
async def test_context_backed_call_preserves_classification_validation_and_exact_raw_result(world):
    from dataclasses import replace

    from eaief.model import ContextPackage
    from eaief.model.context_address import context_ref as package_ref
    from tests.acceptance.test_context_projection import command, service
    from tests.catalog.examples import finding
    from tests.requirements.examples import gate, register, requirement, source, spec, workshop

    w = world
    dest = w.target(prefix="dst")
    await w.install(permit("*"), destinations={dest.id: "public"})
    ctx = w.request()
    decision = await w.service.enforce(
        ctx, "egress.model", dest, attributes=JsonObject({"classification": "public"})
    )
    context_ref = w.target(kind="context", prefix="ctx")
    package = ContextPackage(
        id=context_ref.id,
        revision=1,
        tenant=ctx.tenant,
        created_by=ctx.principal,
        created_at=w.database.clock.now(),
        task=w.target(kind="task", prefix="tsk"),
        items=(),
        classification="public",
        tokens=TokenUsage(basis="unknown", count=None),
        egress_decision=Ref("policy_decision", decision.id, 1, ctx.tenant),
    )
    async with transaction(w.database.store, ctx) as u:
        await (await u.repository(ContextPackage)).append(package, 0)
        assert await (await u.repository(ContextPackage)).get(context_ref) == package
    schema = {
        "type": "object",
        "properties": {"count": {"type": "integer"}},
        "required": ["count"],
    }
    catalogue, gates = await workshop(w)
    contexts, adapter = await service(w, gates)
    contexts.destinations[adapter] = replace(
        contexts.destinations[adapter], resource=dest, model=MODEL, output_schema=JsonObject(schema)
    )
    await w.install(permit("*"), destinations={dest.id: "public"})
    task_spec = spec(w)
    await register(w, gates, package.task, task_spec, (requirement(w),))
    await source(
        catalogue,
        {"record": finding(task_spec.subjects, "Four records in force.")},
        task_spec.subjects,
    )
    catalogue.later()
    g = gate(w, package.task)
    await gates.evaluate(w.request(), g)
    made = await contexts.project(w.request(), command(w, package.task, g.stage, adapter))
    assert made.output_schema == JsonObject(schema)
    active = package_ref(made)
    async with peer() as (url, received, replies, connections):
        model = provider(w, dest, url, Keys())
        model.context_inputs = contexts
        details = {"id": context_ref.id, "revision": 1, "tenant": ctx.tenant, "kind": "context"}
        with pytest.raises(
            InvalidValue, match=r"^Redeem a stored package at the context completion entry point\.$"
        ):
            await model.complete(ctx, request(context=details, classification="confidential"))
        with pytest.raises(MissingRecord, match=r"^Context unavailable\.$"):
            await model.complete_context(w.request(), package.task, g.stage, adapter, context_ref)
        assert not received and not connections
        from eaief.adapters.models.validation import InvalidModelOutput
        from eaief.kernel.errors import DeliveryFailed

        for text, valid in [
            (' {"count":4} ', True),
            ('{"count":"4"}', False),
            (' {"count":4} ', True),
        ]:
            raw = EXCHANGE["response"] | {
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": text},
                    }
                ]
            }
            replies.append((200, canonical_json(raw)))
            if valid:
                result = await model.complete_context(
                    w.request(), package.task, g.stage, adapter, active
                )
                assert result.text == text
                row = await model.readback(ctx, result.observation.id)
                assert row.call.state == "completed"
            else:
                with pytest.raises(InvalidModelOutput) as invalid:
                    await model.complete_context(
                        w.request(), package.task, g.stage, adapter, active
                    )
                assert invalid.value.raw_output == text and text not in str(
                    invalid.value.problem_details()
                )
                async with transaction(w.database.store, ctx, False) as u:
                    records = await (await u.repository(ModelObservation)).list()
                row = next(r for r in records if r.call.state == "failed")
            assert (
                row.output == text
                and row.egress_decision is not None
                and row.call.classification == "public"
            )
            async with transaction(w.database.store, ctx, False) as u:
                stored = await (await u.repository(ModelInputRecord)).get(row.input_record)
            assert (
                stored.context == active and stored.direct is None and stored.observed_input is None
            )
            reproduced = await contexts.reproduce(ctx, package.task, row.input_record)
            assert reproduced.state == "available" and reproduced.wire == received[-1][0]
            assert json.loads(reproduced.wire)["response_format"]["json_schema"]["schema"] == schema
        configured = contexts.destinations[adapter]
        contexts.destinations[adapter] = replace(configured, output_schema=None)
        with pytest.raises(
            PolicyDenied,
            match=r"^The package needs a new projection for this model configuration\.$",
        ):
            await model.complete_context(w.request(), package.task, g.stage, adapter, active)
        assert len(connections) == len(received) == 3
        contexts.destinations[adapter] = configured
        assert (
            await contexts.prepare_context(
                w.request(), package.task, g.stage, adapter, active, dest, MODEL
            )
        ).output_schema == JsonObject(schema)
        for status, raw in ((429, b"untrusted provider message"), (200, b"\xff")):
            replies.append((status, raw))
            with pytest.raises(DeliveryFailed):
                await model.complete(w.request(), request())
        assert len(received) == len(connections) == 5
        caps = await model.capabilities(ctx)
        assert "completion" in caps.capabilities and "unknown_token_count" in caps.capabilities
        assert (await model.count_tokens(ctx, request())).basis == "unknown"
        with pytest.raises(InvalidValue):
            await model.complete(w.request(), request(model="different"))
        with pytest.raises(InvalidValue):
            await model.cancel(ctx, "no-such-call")


@pytest.mark.anyio
@pytest.mark.parametrize("cancel_by", ["explicit", "caller"])
async def test_cancel_closes_the_completion_and_records_one_non_success(world, cancel_by):
    import asyncio

    import anyio

    from eaief.kernel.errors import DeliveryFailed

    w = world
    dest = w.target(prefix="dst")
    await w.install(permit("*"), destinations={dest.id: "public"})
    accepted = asyncio.Event()
    closed = asyncio.Event()
    handler_done = asyncio.Event()
    body_seen = []

    async def serve(reader, writer):
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            size = int(
                next(
                    line
                    for line in headers.splitlines()
                    if line.lower().startswith(b"content-length:")
                ).split(b":")[1]
            )
            body_seen.append(await reader.readexactly(size))
            accepted.set()
            assert await reader.read() == b""
            closed.set()
        finally:
            writer.close()
            await writer.wait_closed()
            handler_done.set()

    ctx = w.request()
    active_before = set(asyncio.all_tasks())
    async with single_connection(serve) as port:
        model = provider(w, dest, f"http://127.0.0.1:{port}/synthetic", Keys())
        task = asyncio.create_task(model.complete(ctx, request()))
        with anyio.fail_after(5):
            await accepted.wait()
            with pytest.raises(InvalidValue):
                await model.complete(ctx, request())
            with pytest.raises(InvalidValue):
                await model.cancel(replace(ctx, principal="other reader"), ctx.request_id)
            if cancel_by == "explicit":
                await model.cancel(ctx, ctx.request_id)
                with pytest.raises(DeliveryFailed):
                    await task
            else:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            await closed.wait()
            await handler_done.wait()
    assert asyncio.all_tasks() == active_before and not model._active and len(body_seen) == 1
    async with transaction(w.database.store, ctx, False) as u:
        (only,) = await (await u.repository(ModelObservation)).list()
    assert (
        only.call.state == "cancelled" and only.output is None and only.call.cost.basis == "unknown"
    )
    assert only.call.prompt_tokens.count is None and only.call.completion_tokens.count is None


@pytest.mark.anyio
async def test_tools_and_credential_controls_at_the_public_completion_boundary(
    world, revisions, caplog
):
    from eaief.adapters.models.validation import InvalidModelOutput
    from eaief.kernel.errors import DeliveryFailed

    w = world
    dest = w.target(prefix="dst")
    keys = Keys()
    await w.install(permit("*"), destinations={dest.id: "public"})
    shape = {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]}
    offered = revisions("cap") | dict(
        name="count_files",
        input_schema=shape,
        output_schema={},
        effect="read",
        permissions=[],
        cost_unit="call",
        supports_idempotency=True,
    )
    async with peer() as (url, received, replies, connections):
        model = provider(w, dest, url, keys)
        for args, valid in [('{"count":4}', True), ('{"count":"4"}', False), ('{"count":4}', True)]:
            msg = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "type": "function",
                        "id": "proposal",
                        "function": {"name": "count_files", "arguments": args},
                    }
                ],
            }
            raw = EXCHANGE["response"] | {
                "choices": [{"index": 0, "finish_reason": "tool_calls", "message": msg}]
            }
            replies.append((200, canonical_json(raw)))
            if valid:
                final = await model.complete(w.request(), request(tools=[offered]))
                assert final.trust == "untrusted" and final.tool_calls[0].unpack()["arguments"] == {
                    "count": 4
                }
                saved = await model.readback(w.ctx, final.observation.id)
                assert saved.call.tool_calls == final.tool_calls
            else:
                with pytest.raises(InvalidModelOutput) as refused:
                    await model.complete(w.request(), request(tools=[offered]))
                assert refused.value.raw_output == args
        secret = keys.value.get_secret_value()
        escaped = "".join(f"\\u{ord(ch):04x}" for ch in secret)
        envelope = EXCHANGE["response"] | {
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "SAFE_PLACEHOLDER"},
                }
            ]
        }
        escaped_response = json.dumps(envelope).replace("SAFE_PLACEHOLDER", escaped).encode()
        for value in [secret.encode(), escaped_response]:
            replies.append((200, value))
            with pytest.raises(DeliveryFailed) as refused:
                await model.complete(w.request(), request())
            assert (
                secret not in str(refused.value.problem_details())
                and refused.value.__context__ is None
            )
        async with transaction(w.database.store, w.ctx, False) as u:
            for row in await (await u.repository(ModelObservation)).list():
                assert secret not in row.model_dump_json()
        replies.append((200, canonical_json(EXCHANGE["response"])))
        assert (await model.complete(w.request(), request())).text == TEXT
        assert secret not in caplog.text and len(received) == len(connections) == 6


@pytest.mark.anyio
async def test_pre_send_verification_failure_never_reaches_resolver(world, monkeypatch):
    w = world
    dest = w.target(prefix="dst")
    await w.install(permit("*"), destinations={dest.id: "public"})
    async with peer() as (url, received, replies, connections):
        model = provider(w, dest, url, Keys())
        commits = SQLUnit.commit
        reads = RevisionRepository.get
        verify = set()
        calls = []

        async def read(repo, ref):
            result = await reads(repo, ref)
            if isinstance(result, ModelObservation) and not repo.scope.write:
                verify.add(id(repo.scope))
            return result

        async def no_ack(unit):
            await commits(unit)
            if id(unit.scope) in verify:
                verify.discard(id(unit.scope))
                raise CommitOutcomeUnknown("Synthetic reader acknowledgement lost.")

        resolve = model.transport._http.client.resolve

        async def observed(host, port):
            calls.append(port)
            return await resolve(host, port)

        monkeypatch.setattr(model.transport._http.client, "resolve", observed)
        with monkeypatch.context() as patch:
            patch.setattr(RevisionRepository, "get", read)
            patch.setattr(SQLUnit, "commit", no_ack)
            with pytest.raises(ObservationUnconfirmed) as problem:
                await model.complete(w.request(), request())
        assert not calls and not received and not connections
        assert (await model.readback(w.ctx, problem.value.observation)).call.state == "incomplete"
        replies.append((200, canonical_json(EXCHANGE["response"])))
        assert (await model.complete(w.request(), request())).text == TEXT
        assert len(calls) == len(received) == len(connections) == 1


@pytest.mark.anyio
async def test_public_completion_confirmation_kit_on_a_native_store(world, monkeypatch):
    from eaief.ports.testing.models import check_completion_confirmation

    w = world
    dest = w.target(prefix="dst")
    await w.install(permit("*"), destinations={dest.id: "public"})
    writes = Writes(monkeypatch)
    async with peer() as (url, received, replies, connections):
        model = provider(w, dest, url, Keys())
        for fault in (None, (2, "rollback"), (2, "landed"), None):
            writes.fault = fault
            replies.append((200, canonical_json(EXCHANGE["response"])))
            await check_completion_confirmation(
                model,
                w.request(),
                request(),
                model.readback,
                expected_text=TEXT,
                acknowledged=fault is None,
                landed=fault != (2, "rollback"),
            )
        assert len(received) == len(connections) == 4


@pytest.mark.anyio
async def test_historical_observation_reads_from_native_storage_byte_for_byte(database):
    from tests.storage.examples import context

    original = (FILES / "stored-model-observation-v4.json").read_bytes()
    row = ModelObservation.model_validate_json(original)
    inp = ModelInputRecord.model_validate_json(
        (FILES / "stored-context-input-v3.json").read_bytes()
    )
    ctx = context(row.tenant)
    async with transaction(database.store, ctx) as unit:
        await (await unit.repository(ModelInputRecord)).append(inp, 0)
        await (await unit.repository(ModelObservation)).append(row, 0)
    async with transaction(database.store, ctx, False) as unit:
        saved = await (await unit.repository(ModelObservation)).get(
            Ref("model_observation", row.id, 1, row.tenant)
        )
    assert wire(saved) == original and saved.call is None
    assert saved.digest == "sha256:8eb49163b9d6057a8b42bc9355e96c43c7034c1a25cb6e518de13d5966d562a9"
