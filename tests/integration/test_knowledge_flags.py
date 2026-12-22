"""A delivery that relied on a stopped item is flagged, and a reviewer closes the flag (229.32)."""

from dataclasses import replace

import pytest

from eaief import model as m
from eaief.kernel.errors import PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import KnowledgeFlags
from eaief.services.verification.read import FlagView
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.integration.test_knowledge_reviews import audit
from tests.integration.test_knowledge_tasks import item, pending, revoke
from tests.policy.examples import permit
from tests.requirements.examples import meta

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]


async def stored(w, *versions):
    """The stored delivery rows, wire included, and the notices naming each version."""
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        data = await delivery_data(unit)
        rows = [(await data.get(v)).model_dump_json() for v in versions]
        notices = await (await unit.repository(m.InvalidationNotice)).list()
    named = [[e for n in notices for e in n.effects or () if e.target == v] for v in versions]
    return rows, named


async def views(t, *versions):
    w = t.w
    return [await t.gate.reader.read(w.request(), t.task, v, raw=True) for v in versions]


async def version(t, text):
    w = t.w
    return await publish(t, release(t, await observe(w, t.ctx, t.adapter, t.package, text)))


@pytest.mark.case("knowledge-stop-flags-delivery")
async def test_a_delivery_that_relied_on_a_stopped_item_is_flagged_and_closed(world):
    w = world
    t = await scene(w)
    text = raw(part(t))
    case, active = await item(w, t.task)
    second, row, _, _ = await version(t, text)
    assert row.disposition == "released"
    kept, _ = await stored(w, second)
    [seen] = await views(t, second)
    assert seen.flags == () and seen.raw_answer == text

    await revoke(w, case, active)
    # Raw: the stop names the version that relied on the item, flagged in its own transaction.
    rows, named = await stored(w, second)
    assert rows == kept
    assert [[(e.operation, e.status) for e in n] for n in named] == [[("flag", "done")]]
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        [(_, flag)] = await (await knowledge_data(unit)).flagged(second)
    # Delivered: both readers see the flag with the stop's reason; the answers are unchanged.
    [flagged] = await views(t, second)
    opened = FlagView(flag, "open", "Withdrawn.")
    assert flagged.flags == (opened,) and replace(flagged, flags=()) == seen
    plain = await t.gate.reader.read(w.request(), t.task, second)
    assert plain.flags == (opened,) and plain.delivered_answer == seen.delivered_answer

    flags = KnowledgeFlags(w.service)
    [listed] = await flags.list(w.request(), "open")
    assert (listed.target, listed.status, listed.outcome) == (second, "open", None)
    stale = Ref(flag.kind, flag.id, 2, flag.tenant)
    close = closing(w, flag, "flag")
    # Closing is a governed action of its own: a reviewer without it is refused, and nothing moves.
    await w.install(
        permit("*"), {"id": "no-close", "action": "knowledge.flag.close", "effect": "forbid"}
    )
    with pytest.raises(PolicyDenied):
        await flags.close(w.request(), close)
    assert [f.status for f in await flags.list(w.request(), "open")] == ["open"]
    await w.install(permit("*"))
    with pytest.raises(StorageConflict):
        await flags.close(w.request(), closing(w, stale, "stale"))
    closed = await flags.close(w.request(), close)
    assert await flags.close(w.request(), close) == closed
    with pytest.raises(StorageConflict):
        await flags.close(w.request(), closing(w, flag, "again"))
    assert await flags.list(w.request(), "open") == ()
    [done] = await flags.list(w.request(), "closed")
    assert (done.revision, done.status, done.outcome) == (2, "closed", close.outcome)
    [record] = [r for r in await audit(w, "knowledge.flag.close") if "closed" in r]
    assert record["outcome"] == close.outcome and record["target"]["id"] == second.id
    # Closing records the review only: the item stays revoked, the task's notice stays pending
    # and the delivery is as it was.
    assert (await views(t, second))[0].flags == (FlagView(closed, "closed", "Withdrawn."),)
    assert (await stored(w, second))[0] == kept
    assert await pending(w, t.task)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        rows = await (await unit.repository(m.KnowledgeItem)).history(active.id)
    assert rows[-1].state == "revoked"


def closing(w, flag, key):
    return m.CloseKnowledgeFlag(
        **meta(w, "cmd"), idempotency_key=key, flag=flag, outcome="Re-checked: still correct."
    )


@pytest.mark.case("knowledge-stop-withheld-lineage")
async def test_only_versions_after_the_use_are_named_and_a_withheld_one_is_not_flagged(world):
    """A version released before the task used the item does not rest on it. A withheld result
    was never delivered: the stop names it for its lineage, opens no flag, and its raw answer
    stays behind the same read guard."""
    w = world
    t = await scene(w)
    first, _, _, _ = await version(t, raw(part(t)))
    case, active = await item(w, t.task)
    mixed = raw(part(t), part(t, value="different"))
    held, row, _, _ = await version(t, mixed)
    assert row.disposition == "withheld" and row.raw_answer == mixed and held.revision == 2
    kept, _ = await stored(w, first, held)
    seen = await views(t, first, held)
    await revoke(w, case, active)
    rows, named = await stored(w, first, held)
    assert rows == kept
    assert [[(e.operation, e.status) for e in n] for n in named] == [[], [("lineage", "done")]]
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        data = await knowledge_data(unit)
        assert await data.marks(first) == await data.marks(held) == ()
    assert await views(t, first, held) == seen and [v.flags for v in seen] == [(), ()]
    plain = await t.gate.reader.read(w.request(), t.task, held)
    assert (plain.delivered_answer, plain.flags) == (None, ())
    assert not hasattr(plain, "raw_answer")
    assert await KnowledgeFlags(w.service).list(w.request(), "open") == ()
