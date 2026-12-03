"""Named source failures, bounded source ACL checks and their independent delivered controls."""

import anyio
import pytest

from eaief.adapters.sources.base import SnapshotConnector
from eaief.kernel.errors import InvalidValue
from eaief.model import PolicyAuditRecord
from eaief.ports import transaction
from eaief.services.retrieval import GovernedIndex
from eaief.services.retrieval.plans import Retrieval
from tests.acceptance.test_retrieval_findings import plan_for
from tests.catalog.examples import Workshop
from tests.integration.test_type_registry import snapshot
from tests.policy.examples import permit

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.ac("WP07-A6"),
    pytest.mark.case("live-and-reverified-candidates"),
]


async def test_two_live_sources_distinguish_unavailable_empty_and_captured_hits(world, monkeypatch):
    w = await Workshop(world).install()
    a = await w.source({"first": {"title": "amber"}}, ["a"], "description")
    b = await w.source({"second": {"title": "amber"}}, ["b"], "description")
    await w.ingest(a)
    await w.ingest(b)
    service = Retrieval(GovernedIndex(world.service), sources=w.sources)
    original = SnapshotConnector.search
    calls = []

    async def interrupted(self, ctx, snap, query):
        calls.append((self.binding.source.id, query.text))
        if self.binding.source.id == a.id:
            raise OSError("synthetic offline source")
        return await original(self, ctx, snap, query)

    before, prior_policy, _ = await snapshot(world)
    with monkeypatch.context() as patch:
        patch.setattr(SnapshotConnector, "search", interrupted)
        results = await service.execute(world.ctx, plan_for(world, (a, b), "json", ("live",)))
    assert [(r.source, r.outcome) for r in results] == [(a, "unavailable"), (b, "found")]
    assert [c[0] for c in calls] == [a.id, b.id]
    assert (
        results[1].object_ref is not None
        and results[1].locator == "second.json"
        and results[1].evidence == ()
    )
    (empty,) = await service.execute(
        world.ctx, plan_for(world, (b,), "no matching locator", ("live",))
    )
    assert empty.outcome == "empty" and empty.object_ref is None
    after, new_policy, _ = await snapshot(world)
    assert all(before[n] == after[n] for n in before if n != "revisions")
    assert new_policy["outbox"] == prior_policy["outbox"]
    assert after["revisions"][0] == before["revisions"][0] + 5


async def test_acl_obligation_checks_candidates_before_ranking_with_sibling_and_bound(
    world, monkeypatch
):
    w = await Workshop(world).install()
    source = await w.source(
        {
            "admitted": {"title": "amber"},
            "refused": {"title": "amber amber amber"},
            "error": {"title": "amber amber"},
            "slow": {"title": "amber amber"},
        },
        ["archive"],
        "description",
    )
    await w.ingest(source)
    index = GovernedIndex(world.service)
    await index.consume(world.request())
    service = Retrieval(index, sources=w.sources)
    await world.install(
        permit("retrieval.query", obligations=["verify_acl"]),
        permit("source.read") | {"id": "allow-named-source"},
    )
    calls = []

    async def verify(adapter, caller, locator):
        calls.append(locator)
        if locator == "slow.json":
            await anyio.sleep_forever()
        if locator == "error.json":
            raise OSError("synthetic verification error")
        return locator == "admitted.json"

    kwargs = {"per_source_limit": 1, "limit": 1, "verification_limit": 4}
    with monkeypatch.context() as patch:
        patch.setattr(SnapshotConnector, "verify_acl", verify)
        requested = plan_for(world, (source,), "amber", ("lexical",), **kwargs)
        (positive,) = await service.execute(world.ctx, requested)
        assert positive.outcome == "found" and positive.locator == "json:/title"
        assert set(calls) == {"admitted.json", "refused.json", "error.json", "slow.json"}
        assert positive.method_details is None
        calls.clear()
        (bounded,) = await service.execute(
            world.ctx, plan_for(world, (source,), "amber", ("lexical",), verification_limit=0)
        )
        assert calls == [] and bounded.outcome == "empty"
        assert bounded.method_details.unpack() == {"verification_bound_reached": True}
    async with transaction(world.database.store, world.ctx, False) as unit:
        audits = await (await unit.repository(PolicyAuditRecord)).list()
    note = next(a.details.unpack() for a in audits if a.decision == positive.access_decision)
    assert note["verifications_consumed"] == 4
    assert note["exclusions"] == {
        "verification refused": 1,
        "verification error": 1,
        "verification timeout": 1,
    }
    assert positive.object_ref is not None


async def test_unknown_filters_are_refused_before_source_search(world):
    from eaief.model import Predicate

    w = await Workshop(world).install()
    source = await w.source({"note": {"title": "amber"}}, ["a"], "description")
    request = plan_for(
        world,
        (source,),
        "amber",
        ("live",),
        filters=(Predicate(field="unregistered", operator="eq", operand="value"),),
    )
    with pytest.raises(InvalidValue, match="Unsupported retrieval filter"):
        await Retrieval(GovernedIndex(world.service), sources=w.sources).execute(world.ctx, request)


async def test_live_capture_requires_ingestion_and_filters_quarantine_before_the_result_limit(
    world, tmp_path
):
    from eaief.services.sources import Ingestion
    from tests.catalog.examples import local_source

    w = await Workshop(world).install()
    directory = tmp_path / "capture"
    directory.mkdir()
    (directory / "a-broken.json").write_text("{", encoding="utf-8")
    (directory / "z-accepted.json").write_text('{"station":"Amber"}', encoding="utf-8")
    source = await local_source(w, directory, ["station"], ["description"])
    service = Retrieval(GovernedIndex(world.service), sources=w.sources)

    def request():
        return plan_for(world, (source,), ".json", ("live",), limit=1, per_source_limit=1)

    (before,) = await service.execute(world.ctx, request())
    assert before.outcome == "unavailable" and before.object_ref is None
    intake = Ingestion(w.sources)
    capture = await intake.run(world.request(), source)
    refused = await intake.quarantine(world.request(), source, capture.snapshot, "a-broken.json")
    acquired = await intake.read(world.request(), source, "z-accepted.json")
    assert refused.reason == "parse_failure" and acquired.provenance.snapshot == capture.snapshot
    original, policy, _ = await snapshot(world)
    (released,) = await service.execute(world.ctx, request())
    afterwards, new_policy, _ = await snapshot(world)
    assert released.outcome == "found" and released.locator == "z-accepted.json"
    assert (
        released.object_ref.id == acquired.id and released.object_ref.revision == acquired.revision
    )
    assert released.returned == 1 and released.shortfall == 0 and released.evidence == ()
    assert all(original[n] == afterwards[n] for n in original if n != "revisions")
    assert original["outbox"] == afterwards["outbox"] and policy["outbox"] == new_policy["outbox"]


async def test_stored_result_verifies_only_its_current_locator_again(world, monkeypatch):
    from eaief.kernel.errors import MissingRecord
    from eaief.kernel.refs import Ref

    w = await Workshop(world).install()
    source = await w.source({"note": {"title": "amber"}}, ["a"], "description")
    await w.ingest(source)
    index = GovernedIndex(world.service)
    await index.consume(world.request())
    service = Retrieval(index, sources=w.sources)
    await world.install(
        permit("retrieval.query", obligations=["verify_acl"]),
        permit("source.read") | {"id": "source-access"},
    )
    allowed = True
    calls = []

    async def verify(adapter, caller, locator):
        calls.append(locator)
        return allowed

    monkeypatch.setattr(SnapshotConnector, "verify_acl", verify)
    (record,) = await service.execute(
        world.ctx, plan_for(world, (source,), "amber", ("lexical",), limit=1, verification_limit=1)
    )
    assert record.outcome == "found" and calls == ["note.json"]
    ref = Ref("other_registered", record.id, 1, world.ctx.tenant)
    now = world.database.clock.now()
    allowed = False
    with pytest.raises(MissingRecord):
        await service.read_result(world.ctx, ref, as_of=now)
    allowed = True
    saved = await service.read_result(world.ctx, ref, as_of=now)
    assert saved.object_ref == record.object_ref and saved.method_details is None
    assert calls == ["note.json"] * 3


async def test_named_source_denial_and_external_witness_refusal_have_distinct_outcomes(
    world, monkeypatch
):
    from eaief.model import JsonObject
    from tests.catalog.examples import finding

    w = await Workshop(world).install()
    source = await w.source({"inspection": finding()}, ["kiln"], "inspection")
    await w.ingest(source)
    assert await w.derive(source) > 0
    at = w.later()
    service = Retrieval(GovernedIndex(world.service), sources=w.sources)
    spec = JsonObject({"subjects": ["kiln"], "predicate": "inspection", "known_at": at.isoformat()})

    def request():
        return plan_for(
            world,
            (source,),
            "inspection",
            ("catalogue",),
            catalogue_query=spec,
            verification_limit=1,
        )

    await world.install(permit("retrieval.query", obligations=["verify_acl"]))
    (blocked,) = await service.execute(world.ctx, request())
    assert (
        blocked.outcome == "inaccessible"
        and blocked.evidence == ()
        and blocked.method_details is None
    )
    await world.install(
        permit("retrieval.query", obligations=["verify_acl"]),
        permit("source.read") | {"id": "read-registered-source"},
    )
    allow = False
    visited = []

    async def verify(adapter, caller, locator):
        visited.append(locator)
        return allow

    monkeypatch.setattr(SnapshotConnector, "verify_acl", verify)
    (excluded,) = await service.execute(world.ctx, request())
    assert (
        excluded.outcome == "empty" and excluded.evidence == () and excluded.method_details is None
    )
    allow = True
    (included,) = await service.execute(world.ctx, request())
    assert included.outcome == "found" and len(included.evidence) == 1
    assert included.method_details.unpack()["resolution"]["value"] == "sealed"
    assert visited == ["inspection.json", "inspection.json"]
