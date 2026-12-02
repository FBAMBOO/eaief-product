import pytest

from eaief.kernel.errors import IllegalTransition, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import AuthorityScope, JsonObject
from eaief.model.state_machines import SourceState
from eaief.services.sources import Sources
from tests.policy.examples import permit
from tests.sources.connectors import FIRST, authority, registered

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("WP05-A8"),
    pytest.mark.case("registry-lifecycle"),
]


async def test_registered_source_lifecycle_is_audited_and_idempotent(world, monkeypatch):
    from eaief.adapters.sources.local import MemoryConnector

    seen = []
    revoke = MemoryConnector.revoke

    async def observed(self, ctx, target):
        seen.append(target)
        await revoke(self, ctx, target)

    monkeypatch.setattr(MemoryConnector, "revoke", observed)
    await world.install(permit("source.read"))
    sources = Sources(world.service, {})
    request = world.request()
    target = world.target("source", "src")
    args = (request, target, "memory", JsonObject({"records": FIRST}), {}, authority(), "internal")
    count = await world.chain()
    ref = await sources.register(*args)
    assert await world.chain() == count + 2
    assert await sources.register(*args) == ref
    with pytest.raises(IllegalTransition):
        await sources.transition(world.request(), ref, SourceState.ACTIVE)
    for state in [
        SourceState.VALIDATED,
        SourceState.ACTIVE,
        SourceState.DEGRADED,
        SourceState.ACTIVE,
        SourceState.SUSPENDED,
        SourceState.VALIDATING,
        SourceState.VALIDATED,
        SourceState.ACTIVE,
    ]:
        count = await world.chain()
        ref = await sources.transition(world.request(), ref, state)
        assert await world.chain() == count + 2
        record = await sources.read(world.request(), ref)
        assert record.source.state == state and record.source.authority == authority()
    snap = await sources.snapshot(world.request(), ref)
    snapref = Ref("other_registered", snap.id, 1, snap.tenant)
    assert (await sources.fetch(world.request(), ref, snapref, "one.txt")).raw_bytes(
        20
    ) == b"First text"
    changed = await sources.configure(
        world.request(), ref, JsonObject({"records": {"one.txt": "Updated"}}), {}
    )
    with pytest.raises(StorageConflict):
        await sources.snapshot(world.request(), ref)
    other = AuthorityScope(
        domain="Updated workshop", subjects=("notices",), predicates=("records",)
    )
    assigned = await sources.assign(world.request(), changed, other, "confidential")
    assert (await sources.read(world.request(), assigned)).source.authority == other
    new = await sources.snapshot(world.request(), assigned)
    assert new.id != snap.id
    assert (await sources.fetch(world.request(), assigned, snapref, "one.txt")).raw_bytes(
        20
    ) == b"First text"
    revoked = await sources.transition(world.request(), assigned, SourceState.REVOKED)
    assert (
        seen == [assigned]
        and (await sources.read(world.request(), revoked)).source.state == SourceState.REVOKED
    )
    with pytest.raises(StorageConflict):
        await sources.transition(world.request(), revoked, SourceState.ACTIVE)
    with pytest.raises(StorageConflict):
        await sources.snapshot(world.request(), revoked)


async def test_read_and_admin_actions_use_distinct_permissions(world):
    from dataclasses import replace

    sources = Sources(world.service, {})
    ref = await registered(world, sources)
    with pytest.raises(PolicyDenied):
        await sources.read(world.request(), ref)
    await world.install(permit("*"))
    assert (await sources.read(world.request(), ref)).source.state == SourceState.REGISTERED
    reader = await world.identity.create_principal(
        world.request(), world.target("other_registered", "pri"), "Reader"
    )
    ctx = replace(world.ctx, principal=reader.id)
    with pytest.raises(PolicyDenied):
        await sources.assign(world.request(ctx), ref, authority(), "restricted")
    assert (await sources.read(world.request(), ref)).source.classification_ceiling == "internal"
    validated = await sources.transition(world.request(), ref, SourceState.VALIDATED)
    active = await sources.transition(world.request(), validated, SourceState.ACTIVE)
    with pytest.raises(PolicyDenied):
        await sources.transition(world.request(ctx), active, SourceState.REVOKED)
    assert (await sources.snapshot(world.request(ctx), active)).source == active
