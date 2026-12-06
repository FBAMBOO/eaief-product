"""Exercise projection on stored gate decisions and exact English evidence on both stores."""

from datetime import timedelta

import pytest
from sqlalchemy import select, update

from eaief.adapters.storage.schema import context_indexes
from eaief.kernel.errors import InvalidValue, StorageConflict, StorageIntegrity
from eaief.model import (
    ContextBlock,
    ContextPackage,
    EmbeddingSegment,
    Evidence,
    InformationObject,
    ProjectContext,
    TokenUsage,
)
from eaief.model.context import ContextBudget, StrategyVersion
from eaief.model.context_address import context_ref, lineage
from eaief.model.information import LifecycleStatus
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.services.context import ContextDestination, ContextService
from eaief.services.requirements import Requirements
from eaief.services.requirements.store import reference
from eaief.services.retrieval.embedding import read_embedding_segments
from tests.acceptance.test_catalogue_findings import source_case
from tests.catalog.examples import finding
from tests.oracles.context import package_digest
from tests.policy.examples import permit
from tests.requirements.examples import (
    gate,
    meta,
    register,
    requirement,
    revise,
    source,
    spec,
    workshop,
)
from tests.storage.examples import bind_admin

pytestmark = [pytest.mark.acceptance, pytest.mark.anyio, pytest.mark.ac("AC-08")]


async def service(w, gates):
    adapter, destination = w.target("adapter", "adp"), w.target("other_registered", "dst")
    await w.install(permit("*"), destinations={destination.id: "restricted"})

    async def count(ctx, request):
        return TokenUsage(
            basis="estimated",
            count=len(request.messages[0].content.encode()),
            estimator="test byte counter",
        )

    return ContextService(
        gates,
        {
            adapter: ContextDestination(
                destination,
                "Test model",
                StrategyVersion(name="test byte counter", version="1"),
                count,
                ContextBudget(maximum=None),
            )
        },
    ), adapter


def command(w, target, stage, adapter):
    return ProjectContext(
        **meta(w, "cmd"),
        idempotency_key=w.service.ids.new("req"),
        task=target,
        stage=stage,
        adapter=adapter,
    )


async def citations(w, package):
    async with transaction(w.database.store, w.ctx, False) as unit:
        for item in package.items:
            part = EmbeddingSegment.model_validate_json(item.citation)
            assert (part.object_ref, part.locator) == (item.object_ref, item.locator)
            (content,) = await read_embedding_segments(unit, w.ctx, (part,))
            assert content.text == item.text
            original = await (await unit.repository(InformationObject)).get(part.object_ref)
            assert {s["locator"]: s["text"] for s in original.payload.content.unpack()["segments"]}[
                part.locator
            ] == item.text


@pytest.mark.case("041-open-gap-and-final-finding")
async def test_041_gap_and_positive_same_registered_evidence(world, tmp_path):
    w = world
    catalog, questions = await source_case(w, tmp_path)
    gates = Requirements(w.service, catalog.catalogue)
    projection, adapter = await service(w, gates)
    for i, q in enumerate(questions):
        pair = tuple(q["subjects"])
        task = w.target("task", "tsk")
        s = spec(w, kind=f"Case 041 query {i}", left=pair[0], right=pair[1])
        member = requirement(
            w,
            left=pair[0],
            right=pair[1],
            predicate=q["predicate"],
            priority="required" if i else "optional",
        )
        members = [member]
        if not i:
            required_task = w.target("task", "tsk")
            required_spec = spec(w, kind="Case 041 required finding", left=pair[0], right=pair[1])
            required_member = requirement(w, left=pair[0], right=pair[1], predicate=q["predicate"])
            await register(w, gates, required_task, required_spec, (required_member,))
            required_gate = gate(w, required_task)
            refused_report = await gates.evaluate(w.request(), required_gate)
            refused = await projection.project(
                w.request(), command(w, required_task, required_gate.stage, adapter)
            )
            assert refused_report.decision == "blocked"
            assert refused == ContextBlock(reason="decision", decision=refused_report.decision)
            async with transaction(w.database.store, w.ctx, False) as unit:
                group = lineage(required_task, required_gate.stage, adapter)
                assert await (await context_data(unit)).head(group) is None
            print(f"041 {w.database.name} required raw=blocked delivered={refused.reason} rows=0")
            protocol = "inspection-protocol"
            members.append(requirement(w, left=pair[0], right=pair[1], predicate=protocol))
            await source(
                catalog,
                {
                    "protocol": finding(pair, "A signed review is required.")
                    | {"predicate": protocol}
                },
                pair,
                protocol,
            )
            catalog.later()
        await register(w, gates, task, s, tuple(members))
        g = gate(w, task)
        report = await gates.evaluate(w.request(), g)
        raw = await catalog.resolve(
            pair, q["predicate"], w.database.clock.now(), w.database.clock.now()
        )
        delivered = await projection.project(w.request(), command(w, task, g.stage, adapter))
        print(
            f"041 {w.database.name} {pair} raw={raw.kind} gate={report.decision} delivered={type(delivered).__name__}"
        )
        assert isinstance(delivered, ContextPackage)
        assert delivered.sufficiency_report == reference(report)
        if i == 0:
            assert raw.kind == "unknown" and q["supported_conclusion"] is None
            async with transaction(w.database.store, w.ctx, False) as unit:
                evidence = await unit.repository(Evidence)
                records = [await evidence.get(ref) for ref in raw.witnesses]
            assert {r.record_status for r in records} == {"draft", "withdrawn"}
            assert all(
                set(r.subjects) == set(pair) and r.predicate == q["predicate"] for r in records
            )
            referenced = {i.evidence for i in delivered.items}
            referenced.update(ref for group in delivered.conflicts for ref in group.sides)
            referenced.update(o.evidence for o in delivered.omissions)
            assert referenced.isdisjoint(raw.witnesses)
            assert report.decision == "conditional"
            assert [item.predicate for item in delivered.items] == [protocol]
            assert delivered.conditions[0].requirement == reference(member)
            (gap,) = delivered.open_gaps
            assert (gap.requirement, gap.subjects, gap.reason) == (
                reference(member),
                pair,
                "unverified",
            )
        else:
            assert raw.kind == "fact" and report.decision == "ready" and not delivered.open_gaps
            (item,) = delivered.items
            assert (
                item.text == str(q["supported_conclusion"]).lower()
                if isinstance(q["supported_conclusion"], bool)
                else item.text == q["supported_conclusion"]
            )
            assert item.subjects == pair and item.standing == ("final",) and item.pinned
            assert item.predicate == q["predicate"] and set(pair) <= set(item.authority.subjects)
        await citations(w, delivered)
        assert package_digest(delivered) == delivered.content_digest


@pytest.mark.case("gate-decision-and-stale-controls")
@pytest.mark.parametrize(
    "mode", ["ready", "conditional", "blocked", "awaiting_input", "not_applicable", "not_evaluated"]
)
async def test_each_decision_and_current_specification(world, mode):
    w = world
    catalog, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    task = w.target("task", "tsk")
    specification = spec(w)
    hard = requirement(w)
    members = (
        ()
        if mode == "not_evaluated"
        else (requirement(w, priority="optional"),)
        if mode == "not_applicable"
        else (hard,)
    )
    if mode == "conditional":
        members += (requirement(w, priority="optional", predicate="second assessment"),)
    if mode in ("ready", "conditional", "awaiting_input"):
        await source(
            catalog, {"primary": finding(specification.subjects, "Passed")}, specification.subjects
        )
    await register(
        w,
        gates,
        task,
        specification,
        members,
        LifecycleStatus.CANDIDATE if mode == "awaiting_input" else LifecycleStatus.ACTIVE,
    )
    catalog.later()
    g = gate(w, task)
    absent = await projection.project(w.request(), command(w, task, g.stage, adapter))
    assert absent == ContextBlock(reason="no_report")
    report = await gates.evaluate(w.request(), g)
    assert report.decision == mode
    cmd = command(w, task, g.stage, adapter)
    ctx = w.request()
    result = await projection.project(ctx, cmd)
    print(f"{w.database.name} raw={mode} delivered={type(result).__name__}")
    if mode in ("ready", "conditional", "not_applicable"):
        assert isinstance(result, ContextPackage) and result.content_digest == package_digest(
            result
        )
        assert await projection.project(ctx, cmd) == result
        w.database.clock.advance(timedelta(seconds=1))
        assert await projection.project(w.request(), command(w, task, g.stage, adapter)) == result
        assert not result.predecessor and result.revision == 1
        if mode == "conditional":
            (gap,) = result.open_gaps
            (condition,) = result.conditions
            assert (
                gap.requirement == condition.requirement == reference(members[1])
                and condition.text == report.conditions[0]
            )
        await citations(w, result)
        changed = revise(specification, revision=2, objective="Read the revised criteria.")
        await gates.specifications.submit(w.request(), task, changed)
        stale = await projection.project(w.request(), command(w, task, g.stage, adapter))
        assert stale == ContextBlock(reason="stale", decision=mode)
        await gates.evaluate(w.request(), gate(w, task, g.stage))
        successor = await projection.project(w.request(), command(w, task, g.stage, adapter))
        assert successor.predecessor == context_ref(result) and successor.revision == 2
        assert await projection.project(ctx, cmd) == result
    else:
        assert result == ContextBlock(reason="decision", decision=mode)
        assert await projection.project(ctx, cmd) == result
        async with w.database.admin.begin() as con:
            await bind_admin(con, w.ctx)
            assert (await con.execute(select(context_indexes["context_packages"]))).first() is None
    forgery = (
        revise(report, decision="ready", assessments=[], conditions=[], gaps=[], awaited_input=[])
        if report.profile and report.unevaluated_reason is None
        else report
    )
    with pytest.raises(TypeError):
        await projection.project(w.request(), cmd, report=forgery)


@pytest.mark.case("immutable-envelope-and-source-content")
async def test_storage_immutability_and_tamper_controls(world):
    w = world
    catalog, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    task = w.target("task", "tsk")
    s = spec(w)
    await register(w, gates, task, s, (requirement(w),))
    await source(catalog, {"inspection": finding(s.subjects, "Original finding")}, s.subjects)
    await source(
        catalog,
        {"irrelevant": finding(s.subjects, "Unrequested cost") | {"predicate": "cost"}},
        s.subjects,
        "cost",
    )
    catalog.later()
    g = gate(w, task)
    report = await gates.evaluate(w.request(), g)
    await source(catalog, {"another": finding(s.subjects, "Unseen later finding")}, s.subjects)
    cmd = command(w, task, g.stage, adapter)
    result = await projection.project(w.request(), cmd)
    assert {x.evidence for x in result.items} == set(report.evidence)
    assert [x.text for x in result.items] == ["Original finding"]
    ref = context_ref(result)
    async with transaction(w.database.store, w.ctx) as unit:
        store = await context_data(unit)
        assert await store.get(ref) == result
        assert not hasattr(store, "update") and not hasattr(store, "delete")
    with pytest.raises(StorageConflict):
        async with transaction(w.database.store, w.ctx) as unit:
            await (await context_data(unit)).append(result)
    for candidate in (result, revise(result, content_digest=None)):
        with pytest.raises(InvalidValue):
            async with transaction(w.database.store, w.ctx) as unit:
                await (await unit.repository(ContextPackage)).append(candidate, 0)
    packages, items = context_indexes.values()
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        manifest = (await con.execute(select(packages.c.manifest))).scalar_one()
        assert b"Original finding" not in manifest
        assert (await con.execute(select(items.c.body))).scalar_one() == b"Original finding"
        await con.execute(
            update(items).where(items.c.tenant == w.ctx.tenant).values(body=b"Changed")
        )
    with pytest.raises(StorageIntegrity):
        async with transaction(w.database.store, w.ctx, False) as unit:
            await (await context_data(unit)).get(ref)
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        await con.execute(
            update(items).where(items.c.tenant == w.ctx.tenant).values(body=b"Original finding")
        )
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert await (await context_data(unit)).get(ref) == result


@pytest.mark.case("conflict-sides-standings-and-hard-witness-staleness")
async def test_conflict_disclosure_and_lost_hard_witness(world):
    from eaief.model.state_machines import SourceState

    w = world
    catalog, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    task = w.target("task", "tsk")
    s = spec(w)
    hard = requirement(w)
    optional = requirement(w, priority="optional", predicate="temperature")
    await register(w, gates, task, s, (hard, optional))
    primary = await source(catalog, {"hard": finding(s.subjects, "Pass")}, s.subjects)

    def side(label):
        return {"status": finding(s.subjects, label) | {"predicate": "temperature"}}

    first = await source(catalog, side("Hot"), s.subjects, "temperature")
    await source(catalog, side("Cold"), s.subjects, "temperature")
    catalog.later()
    g = gate(w, task)
    report = await gates.evaluate(w.request(), g)
    assert report.decision == "conditional"

    async def build():
        return await projection.project(w.request(), command(w, task, g.stage, adapter))

    before = await build()
    assert {i.text for i in before.items if i.kind == "conflict"} == {"Hot", "Cold"}
    assert set(before.conflicts[0].sides) == {
        i.evidence for i in before.items if i.kind == "conflict"
    }
    assert all(i.pinned and i.standing == ("final",) for i in before.items)
    catalog.later()
    updated = await catalog.sources.configure(
        w.request(), first, catalog.configuration(side("Warm")), {}
    )
    await catalog.ingest(updated)
    await catalog.derive(updated)
    historical = await build()
    assert {i.text for i in historical.items if i.kind == "conflict"} == {"Hot", "Cold"}
    by_text = {i.text: i for i in historical.items}
    assert "superseded" in by_text["Hot"].standing and by_text["Cold"].standing == ("final",)
    assert historical.predecessor == context_ref(before)
    await catalog.sources.transition(w.request(), primary, SourceState.REVOKED)
    refused = await build()
    assert refused == ContextBlock(reason="stale", decision="conditional")


@pytest.mark.case("only-readable-conflict-sides")
async def test_three_side_conflict_after_access_changes(world):
    from eaief.model.state_machines import SourceState

    w = world
    catalog, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    task = w.target("task", "tsk")
    s = spec(w)
    await register(
        w, gates, task, s, (requirement(w), requirement(w, priority="optional", predicate="heat"))
    )
    await source(catalog, {"hard": finding(s.subjects, "Pass")}, s.subjects)
    sources = []
    for label in ("Cold", "Warm", "Hot"):
        raw = {"observation": finding(s.subjects, label) | {"predicate": "heat"}}
        sources.append(await source(catalog, raw, s.subjects, "heat"))
    catalog.later()
    g = gate(w, task)
    report = await gates.evaluate(w.request(), g)
    assert report.decision == "conditional"
    assert len(next(a.conflict_sides for a in report.assessments if a.conflict_sides)) == 3

    async def build():
        return await projection.project(w.request(), command(w, task, g.stage, adapter))

    full = await build()
    evidence = {i.text: i.evidence for i in full.items if i.kind == "conflict"}
    assert set(evidence) == {"Cold", "Warm", "Hot"}
    await catalog.sources.transition(w.request(), sources[2], SourceState.REVOKED)
    visible = await build()
    assert isinstance(visible, ContextPackage)
    assert {i.text for i in visible.items} == {"Cold", "Warm", "Pass"}
    assert set(visible.conflicts[0].sides) == {evidence["Cold"], evidence["Warm"]}
    assert evidence["Hot"].id not in visible.model_dump_json()
    await catalog.sources.transition(w.request(), sources[1], SourceState.REVOKED)
    assert await build() == ContextBlock(reason="stale", decision="conditional")


@pytest.mark.case("legacy-report-and-profile-change")
async def test_unbound_historical_report_and_changed_profile(world, monkeypatch):
    from eaief.adapters.storage.records import RevisionRepository
    from eaief.model import SufficiencyReport

    w = world
    _, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    task = w.target("task", "tsk")
    s = spec(w)
    member = requirement(w, priority="optional")
    installed = await register(w, gates, task, s, (member,))
    g = gate(w, task)
    historical = SufficiencyReport(
        **meta(w, "suf"),
        task=task,
        stage=g.stage,
        profile=reference(installed),
        decision="ready",
        gaps=(),
        evidence=(),
        conditions=(),
    )
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.repository(SufficiencyReport)).append(historical, 0)

    async def build():
        return await projection.project(w.request(), command(w, task, g.stage, adapter))

    original_list = RevisionRepository.list

    async def guarded_list(repository):
        assert repository.model is not SufficiencyReport, "Read all sufficiency reports"
        return await original_list(repository)

    monkeypatch.setattr(RevisionRepository, "list", guarded_list)
    assert await build() == ContextBlock(reason="stale", decision="ready")
    other = w.target("task", "tsk")
    await gates.specifications.submit(w.request(), other, spec(w, kind="Separate task"))
    assert await projection.project(
        w.request(), command(w, other, g.stage, adapter)
    ) == ContextBlock(reason="no_report")
    await gates.evaluate(w.request(), g)
    assert isinstance(await build(), ContextPackage)
    next_profile = revise(installed, revision=2)
    await gates.profiles.install(w.request(), next_profile)
    assert await build() == ContextBlock(reason="stale", decision="not_applicable")
    await gates.evaluate(w.request(), gate(w, task, g.stage))
    assert isinstance(await build(), ContextPackage)


@pytest.mark.case("exact-segment-contract-boundary")
async def test_blank_source_segment_is_never_rewritten_and_plain_text_survives(world):
    from dataclasses import asdict

    from eaief.kernel.canonical import digest
    from eaief.model import JsonObject
    from eaief.model.state_machines import SourceState

    w = world
    cat, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    for position, text in enumerate(("", "    ", "Valid finding", "\x1c")):
        pair = (f"Workshop {position}", "South")
        task = w.target("task", "tsk")
        s = spec(w, kind=f"Covered material {position}", left=pair[0], right=pair[1])
        await register(w, gates, task, s, (requirement(w, left=pair[0], right=pair[1]),))
        origin = await source(cat, {"finding": finding(pair, text)}, pair)
        cat.later()
        g = gate(w, task)
        report = await gates.evaluate(w.request(), g)
        assert report.decision == "ready"
        async with transaction(w.database.store, w.ctx, False) as unit:
            witness = await (await unit.repository(Evidence)).get(report.evidence[0])
            (raw,) = await read_embedding_segments(
                unit,
                w.ctx,
                (EmbeddingSegment(object_ref=witness.object_ref, locator="json:/conclusion"),),
            )
            assert raw.text == text
        caller, cmd = w.request(), command(w, task, g.stage, adapter)
        result = await projection.project(caller, cmd)
        if text not in ("", "    "):
            assert [i.text for i in result.items] == [raw.text]
        else:
            assert result == ContextBlock(reason="blank_text", decision="ready")
            if text == "":
                destination = projection.destinations[adapter]
                original_fingerprint = digest(
                    [
                        asdict(task),
                        g.stage,
                        asdict(adapter),
                        destination.budget.model_dump(mode="json"),
                        asdict(destination.resource),
                        destination.model,
                        destination.tokenizer.model_dump(mode="json"),
                        caller.purpose,
                    ]
                )
                keys = (
                    ("context-request", cmd.idempotency_key),
                    ("context-request-id", caller.request_id),
                )
                async with transaction(w.database.store, w.ctx) as unit:
                    state = await unit.security()
                    for kind, key in keys:
                        address = digest([caller.principal, key])
                        binding = (await state.get(kind, address)).unpack()
                        assert binding["fingerprint"] == original_fingerprint
                        binding["block"]["reason"] = "unrepresentable_text"
                        await state.put(kind, address, JsonObject(binding))
                assert await projection.project(caller, cmd) == result
                async with transaction(w.database.store, w.ctx, False) as unit:
                    for kind, key in keys:
                        stored = await (await unit.security()).get(
                            kind, digest([caller.principal, key])
                        )
                        assert stored.unpack()["block"]["reason"] == "unrepresentable_text"
            await cat.sources.transition(w.request(), origin, SourceState.REVOKED)
            refused = await projection.project(w.request(), command(w, task, g.stage, adapter))
            assert refused == ContextBlock(reason="stale", decision="ready")


@pytest.mark.case("refusals-retries-and-authority-controls")
async def test_egress_refusal_and_retriable_publication_failure(world, monkeypatch):
    from eaief.kernel.errors import SnapshotConflict
    from eaief.services.context import service as projection_module

    w = world
    cat, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    dest = projection.destinations[adapter].resource
    task = w.target("task", "tsk")
    s = spec(w)
    await register(w, gates, task, s, (requirement(w),))
    await source(cat, {"primary": finding(s.subjects, "Present")}, s.subjects)
    cat.later()
    g = gate(w, task)
    await gates.evaluate(w.request(), g)
    await w.install(permit("*"), destinations={})
    blocked = await projection.project(w.request(), command(w, task, g.stage, adapter))
    assert blocked == ContextBlock(reason="egress", decision="ready")
    await w.install(permit("*"), destinations={dest.id: "restricted"})
    ctx = w.request()
    cmd = command(w, task, g.stage, adapter)

    async def fail(*args):
        raise SnapshotConflict("Synthetic publication conflict.")

    with monkeypatch.context() as patch:
        patch.setattr(projection_module, "publish_package", fail)
        with pytest.raises(SnapshotConflict):
            await projection.project(ctx, cmd)
    result = await projection.project(ctx, cmd)
    assert [i.text for i in result.items] == ["Present"]
    with pytest.raises(StorageConflict):
        await projection.project(ctx, command(w, task, "Other stage", adapter))
