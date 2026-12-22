"""Observe source lifecycle, immutable manifests and the inspector through stored task inputs."""

import json
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, update

from eaief.adapters.storage.schema import context_indexes, outbox, revisions, source_indexes
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import (
    ContextDiff,
    ContextPackage,
    DeleteSourceObject,
    EvaluateGate,
    Evidence,
    InformationObject,
    ModelInputRecord,
    PlaceHold,
    PolicyDecision,
)
from eaief.model.context import ContextItemState
from eaief.model.context_address import context_ref
from eaief.model.state_machines import SourceState
from eaief.ports import transaction
from eaief.ports.source_manifest import ManifestEntry
from eaief.services.context import ContextService
from eaief.services.context.inspection import VisibleItem
from eaief.services.knowledge.holds import Holds
from tests.acceptance.test_context_projection import command, service
from tests.catalog.examples import Workshop, finding, local_source
from tests.contract.test_model_observation_recovery import EXCHANGE, MODEL, TEXT, provider
from tests.policy.examples import permit
from tests.requirements.examples import gate, meta, register, requirement, source, spec, workshop
from tests.security.test_provider_transport import Keys, peer
from tests.storage.examples import bind_admin

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08"), pytest.mark.anyio]
S1 = Path(__file__).resolve().parents[2] / "datasets/s1-retrieval/documents.json"


@dataclass
class Scenario:
    catalog: Workshop
    context: ContextService
    adapter: Ref
    task: Ref
    gate: EvaluateGate
    package: ContextPackage
    source: Ref
    sibling: Ref
    path: Path
    visitor: Ref
    manual: str
    card: str
    independent_task: Ref
    independent_package: Ref


async def build_s1(w, tmp_path, monkeypatch):
    catalog, gates = await workshop(w)
    context, adapter = await service(w, gates)
    context.destinations[adapter] = replace(context.destinations[adapter], model=MODEL)
    task = w.target("task", "tsk")
    specification = spec(w, left="Willow", right="Storage")
    await register(
        w,
        gates,
        task,
        specification,
        (
            requirement(w, left="Willow", right="Storage"),
            requirement(w, left="Willow", right="Storage", priority="optional", predicate="manual"),
        ),
    )
    docs = {d["id"]: d["text"] for d in json.loads(S1.read_bytes())}
    card, manual = docs["willow-storage-card"], docs["willow-storage-manual"]
    permanent = await source(
        catalog, {"card": finding(specification.subjects, card)}, specification.subjects
    )
    folder = tmp_path / "source"
    folder.mkdir()
    path = folder / "manual.json"
    path.write_text(
        json.dumps(finding(specification.subjects, manual) | {"predicate": "manual"}),
        encoding="utf-8",
    )
    registered = await local_source(catalog, folder, specification.subjects, ("manual",))
    await catalog.catalogue.register_binding(w.request(), registered, catalog.binding)
    visitor = w.target("other_registered", "pri")
    role = "manual readers"
    await w.identity.set_role(w.request(), w.tenant, role, True)
    await w.identity.create_principal(w.request(), visitor, "Second reader", (role,))
    original = ManifestEntry.document

    def with_acl(entry):
        doc = original(entry).unpack()
        if entry.locator == path.name:
            doc["metadata"]["acl"] = [w.ctx.principal, role]
        return type(original(entry))(doc)

    monkeypatch.setattr(ManifestEntry, "document", with_acl)
    await catalog.ingest(registered)
    await catalog.derive(registered)
    catalog.later()
    g = gate(w, task)
    assert (await gates.evaluate(w.request(), g)).decision == "ready"
    prior_blobs = await blob_rows(w)
    package = await context.project(w.request(), command(w, task, g.stage, adapter))
    assert {i.text for i in package.items} == {manual, card}
    assert await blob_rows(w) == prior_blobs
    independent_task = w.target("task", "tsk")
    separate = spec(w, kind="Archive lookup", left="Archive", right="Depot")
    await register(
        w,
        gates,
        independent_task,
        separate,
        (requirement(w, left="Archive", right="Depot", priority="optional"),),
    )
    independent_gate = gate(w, independent_task)
    assert (await gates.evaluate(w.request(), independent_gate)).decision == "not_applicable"
    independent = await context.project(
        w.request(), command(w, independent_task, independent_gate.stage, adapter)
    )
    assert independent.items == ()
    return Scenario(
        catalog,
        context,
        adapter,
        task,
        g,
        package,
        registered,
        permanent,
        path,
        visitor,
        manual,
        card,
        independent_task,
        context_ref(independent),
    )


async def blob_rows(w):
    table = source_indexes["source_blobs"]
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        return dict(
            (
                await con.execute(
                    select(table.c.key, table.c.document).where(table.c.tenant == w.ctx.tenant)
                )
            ).all()
        )


async def raw_rows(w):
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        packages = context_indexes["context_packages"]
        texts = context_indexes["context_item_texts"]
        return (
            list(
                await con.scalars(
                    select(packages.c.manifest).where(packages.c.tenant == w.ctx.tenant)
                )
            ),
            list(
                await con.execute(
                    select(texts.c.position, texts.c.body, texts.c.erased)
                    .where(texts.c.tenant == w.ctx.tenant)
                    .order_by(texts.c.position)
                )
            ),
            list(
                await con.scalars(
                    select(revisions.c.wire).where(
                        revisions.c.tenant == w.ctx.tenant, revisions.c.model == "ModelInputRecord"
                    )
                )
            ),
        )


async def events(w):
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        rows = await con.execute(select(outbox).where(outbox.c.tenant == w.ctx.tenant))
        return [
            json.loads(row.wire)["data"]["record"]
            for row in rows
            if json.loads(row.wire)["type"] == "eaief.context.invalidated.v1"
        ]


@pytest.mark.ac("AC-17")
@pytest.mark.case("s1-input-package-evidence-source-decision-erasure")
async def test_present_access_and_erasure_from_input(world, tmp_path, monkeypatch):
    w = world
    case = await build_s1(w, tmp_path, monkeypatch)
    cat, context, adapter, task, g, pack = (
        case.catalog,
        case.context,
        case.adapter,
        case.task,
        case.gate,
        case.package,
    )
    src, path, visitor, manual, card = case.source, case.path, case.visitor, case.manual, case.card
    ref = context_ref(pack)
    source_blobs = await blob_rows(w)
    assert await context.inspector.versions(w.request(), task) == (ref,)
    index = next(n for n, item in enumerate(pack.items) if item.text == manual)
    keep = 1 - index
    reader = replace(w.ctx, principal=visitor.id)
    for caller in (w.ctx, reader):
        open_version = await context.reopen(w.request(caller), task, ref)
        assert open_version.verification == "verified" and not open_version.invalidated
        assert [i.item for i in open_version.items] == list(pack.items)
    async with peer() as (url, received, replies, connections):
        live = provider(w, context.destinations[adapter].resource, url, Keys())
        live.context_inputs = context
        client = live.transport._http.client
        resolve = client.resolve

        async def inspect_incomplete(host, port):
            (sent,) = await context.inspector.calls(w.request(), task, ref)
            assert sent.state == "incomplete"
            assert sent.prompt_tokens.basis == sent.completion_tokens.basis == "unknown"
            assert not connections
            return await resolve(host, port)

        monkeypatch.setattr(client, "resolve", inspect_incomplete)
        replies.append((200, canonical_json(EXCHANGE["response"])))
        chunk = await live.complete_context(w.request(), task, g.stage, adapter, ref)
        assert chunk.text == TEXT and len(connections) == 1
        record = (await live.readback(w.request(), chunk.observation.id)).input_record
        chain = await context.inspector.from_input(w.request(), task, record)
        (call,) = await context.inspector.calls(w.request(), task, ref)
        assert (
            call.input_record == record
            and call.state == "completed"
            and call.observation == chunk.observation
        )
        async with transaction(w.database.store, w.ctx, False) as unit:
            assert (await (await unit.repository(ModelInputRecord)).get(record)).context == ref
            header = chain.header.unpack()
            assert header["destination"] == asdict(adapter)
            assert header["tokens"] == pack.tokens.model_dump(mode="json")
            assert header["strategies"] == [s.model_dump(mode="json") for s in pack.strategies]
            decision = await (await unit.repository(PolicyDecision)).get(pack.egress_decision)
            assert header["egress_decision"] == asdict(pack.egress_decision)
            assert decision.action == "egress.model" and decision.effect == "permit"
            for visible in chain.items:
                assert isinstance(visible, VisibleItem)
                evidence = await (await unit.repository(Evidence)).get(visible.item.evidence)
                obj = await (await unit.repository(InformationObject)).get(evidence.object_ref)
                decision = await (await unit.repository(PolicyDecision)).get(
                    visible.access_decision
                )
                assert obj.provenance.source == visible.source == decision.resource
                assert decision.action == "source.read" and decision.effect == "permit"
                captured = await (await unit.repository(PolicyDecision)).get(
                    visible.capture_decision
                )
                assert obj.provenance.access_decision == visible.capture_decision
                assert captured.action == "source.ingest" and captured.effect == "permit"
        original = await raw_rows(w)
        with pytest.raises(StorageConflict, match="source tombstone"):
            await context.invalidate(w.request(), pack.items[index].object_ref, "erased")
        assert manual.encode() in [row.body for row in original[1]]
        assert all(manual.encode() not in val for val in original[0])
        assert (await context.reproduce(w.request(), task, record)).wire == received[0][0]
        await w.identity.assign_roles(w.request(), visitor, ())
        hidden = await context.inspector.from_input(w.request(reader), task, record)
        assert hidden.verification == "withheld"
        assert hidden.items[index].model_dump() == {"position": index, "state": "withheld"}
        assert hidden.items[keep].item.text == card
        assert (await context.reopen(w.request(), task, ref)).items[index].item.text == manual
        assert await raw_rows(w) == original
        self_diff = await context.inspector.diff(w.request(reader), task, ref, ref)
        assert len(self_diff.changes) == len(pack.items)
        assert asdict(self_diff.changes[index]) == {"state": "withheld"}
        assert asdict(self_diff.changes[keep]) == {
            "kind": "retention",
            "before": keep,
            "after": keep,
            "reason": None,
        }
        holds = Holds(w.service, maintenance=w.ctx.principal)
        target = pack.items[index].object_ref
        hold = await holds.place(
            w.request(),
            PlaceHold(
                **meta(w, "cmd"),
                idempotency_key="preserve",
                target=target,
                reason="Keep the workshop manual.",
                expires_at=w.database.clock.now() + timedelta(seconds=10),
            ),
        )
        path.unlink()
        local = DeleteSourceObject(
            **meta(w, "cmd"),
            idempotency_key="remove",
            target=target,
            reason="Withdraw the workshop manual.",
        )
        with pytest.raises(StorageConflict, match="legal hold"):
            await holds.delete_source(w.request(), local)
        assert await raw_rows(w) == original and not await events(w)
        await cat.ingest(src)
        assert await events(w) == [asdict(ref)]
        assert (await context.reopen(w.request(), task, ref)).invalidated
        assert manual.encode() in (await holds.inspect(w.request(), hold)).segments
        w.database.clock.advance(timedelta(seconds=11))
        assert await holds.expire(w.request(), w.tenant, 10) == 1
        assert await holds.expire(w.request(), w.tenant, 10) == 0
        with pytest.raises(MissingRecord):
            await holds.inspect(w.request(), hold)
        await cat.ingest(await cat.sources.current(w.request(), src))
        after = await raw_rows(w)
        current_blobs = await blob_rows(w)
        assert all(
            manual.encode() not in current_blobs[key]
            for key in current_blobs.keys() - source_blobs.keys()
        )
        assert after[0] == original[0] and after[2] == original[2]
        assert all(manual.encode() not in raw for raw in after[0] + after[2])
        assert [(row.body, row.erased) for row in after[1] if row.position == index] == [
            (None, True)
        ]
        assert after[1][keep].body == card.encode() and not after[1][keep].erased
        assert await events(w) == [asdict(ref)]
        assert not (
            await context.reopen(w.request(), case.independent_task, case.independent_package)
        ).invalidated
        assert await context.invalidate(w.request(), pack.items[index].object_ref, "erased") == ()
        assert await raw_rows(w) == after and await events(w) == [asdict(ref)]
        erased = await context.inspector.from_input(w.request(), task, record)
        assert erased.invalidated and erased.verification == "not verifiable: erased item"
        assert (
            erased.items[index] == ContextItemState(position=index, state="erased")
            and erased.items[keep].item.text == card
        )
        restricted = await context.inspector.from_input(w.request(reader), task, record)
        assert (
            restricted.items[index] == ContextItemState(position=index, state="withheld")
            and restricted.verification == hidden.verification
        )
        with pytest.raises(MissingRecord, match="Context unavailable"):
            await context.reproduce(w.request(reader), task, record)
        result = await context.reproduce(w.request(), task, record)
        assert (result.state, result.wire) == ("erased", None)
        with pytest.raises(MissingRecord, match="erased"):
            await live.complete_context(w.request(), task, g.stage, adapter, ref)
        assert len(connections) == 1
    # Even after a genuine erasure, alteration of the surviving body is detectable.
    table = context_indexes["context_item_texts"]
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        await con.execute(
            update(table)
            .where(
                table.c.tenant == w.ctx.tenant,
                table.c.identifier == ref.id,
                table.c.position == keep,
            )
            .values(body=b"Altered stored sentence")
        )
    with pytest.raises(StorageIntegrity, match="digest verification"):
        await context.reopen(w.request(), task, ref)
    with pytest.raises(StorageIntegrity, match="digest verification"):
        await context.reproduce(w.request(), task, record)
    await w.install(
        permit("*"),
        {"id": "hide-packages", "effect": "forbid", "action": "context.read", "kind": "context"},
    )
    for candidate in (ref, w.target("context", "ctx")):
        with pytest.raises(MissingRecord) as denied:
            await context.reopen(w.request(), task, candidate)
        assert str(denied.value) == "Context unavailable."
    assert await context.inspector.versions(w.request(), task) == ()


@pytest.mark.case("source-revocation-marks-only-dependants-and-blocks-call")
async def test_revocation_and_new_version(world, tmp_path, monkeypatch):
    w = world
    case = await build_s1(w, tmp_path, monkeypatch)
    cat, context, adapter, task, g, package = (
        case.catalog,
        case.context,
        case.adapter,
        case.task,
        case.gate,
        case.package,
    )
    src, card = case.source, case.card
    ref = context_ref(package)
    await cat.sources.transition(w.request(), src, SourceState.REVOKED)
    assert await events(w) == [asdict(ref)]
    assert await context.invalidate(w.request(), src, "revoked") == ()
    assert await events(w) == [asdict(ref)]
    invalid = await context.reopen(w.request(), task, ref)
    assert invalid.invalidated
    assert [v.item.text for v in invalid.items if isinstance(v, VisibleItem)] == [card]
    async with peer() as (url, received, replies, connections):
        live = provider(w, context.destinations[adapter].resource, url, Keys())
        live.context_inputs = context
        with pytest.raises(MissingRecord):
            await live.complete_context(w.request(), task, g.stage, adapter, ref)
        assert not connections and not received
        cat.later()
        new = await context.project(w.request(), command(w, task, g.stage, adapter))
        newer = context_ref(new)
        assert new.predecessor == ref and new.revision == 2
        assert await context.inspector.versions(w.request(), task) == (ref, newer)
        diff = await context.diff(w.request(), task, ref, newer)
        async with transaction(w.database.store, w.ctx, False) as unit:
            (raw,) = [
                row
                for row in await (await unit.repository(ContextDiff)).list()
                if row.previous == ref and row.current == newer
            ]
            assert raw.invalidations == tuple(
                item.evidence for item in package.items if item.text == case.manual
            )
            assert raw.retentions == tuple(
                item.evidence for item in package.items if item.text == case.card
            )
            assert not raw.removals
        assert not (
            await context.reopen(w.request(), case.independent_task, case.independent_package)
        ).invalidated
        assert [asdict(change) for change in diff.changes] == [
            {"kind": "retention", "before": pos, "after": 0, "reason": None}
            if item.text == card
            else {"state": "withheld"}
            for pos, item in enumerate(package.items)
        ]
        assert any(isinstance(i, ContextItemState) for i in diff.previous.items)
        replies.append((200, canonical_json(EXCHANGE["response"])))
        assert (
            await live.complete_context(w.request(), task, g.stage, adapter, newer)
        ).text == TEXT
        assert len(connections) == 1
    for wrong in (w.target("task", "tsk"), replace(task, tenant="other-tenant")):
        with pytest.raises(MissingRecord, match="Context unavailable"):
            await context.diff(w.request(), wrong, ref, newer)
