"""Ruling 239: a deleted or withheld source revision is unreachable through earlier snapshots.

Each test keeps the stored state (raw: archive entry, blob bytes, object head) apart from what
the three product reads deliver (snapshot fetch, page of records, historical registration).
"""

import json
from dataclasses import dataclass

import pytest

from eaief import model as m
from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.sources.local import MemoryConnector, MemoryOptions
from eaief.adapters.sources.plugins import Factory
from eaief.kernel.canonical import digest
from eaief.kernel.errors import EAIEFError, InvalidValue, MissingRecord, StorageConflict
from eaief.kernel.plugins import Plugin, discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import InformationObject, JsonObject
from eaief.model.payloads import SOURCE_DOCUMENT
from eaief.model.state_machines import SourceState
from eaief.ports import transaction
from eaief.ports.source_storage import source_data
from eaief.services.knowledge import Holds
from eaief.services.policy import Enforcement
from eaief.services.registry import TypeRegistry
from eaief.services.sources import Ingestion, Sources
from eaief.services.sources.objects import object_head
from tests.catalog.examples import Workshop, local_source
from tests.integration.test_knowledge_ordering import command
from tests.integration.test_source_manifest import activate
from tests.integration.test_type_registry import key
from tests.policy.examples import permit
from tests.unit.test_type_registry import mapping, schema

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

NOTICE, SIBLING, TWIN = "notice.txt", "sibling.txt", "twin.txt"
FIRST = "The kiln inspection notice is open."
CHANGED = "The kiln inspection notice reopened with new hours."
LIVE = "The sibling notice stays current."
SECOND = "The kiln inspection notice second edition."
OVERSIZED = "The kiln inspection notice now carries an attachment too large to admit here."
RULES = {"ingestion": {"raw_bytes": 64}}
# The twin is another object with the same bytes, hence the same digest, as the notice.
RECORDS = {NOTICE: FIRST, SIBLING: LIVE, TWIN: FIRST}


class LiveMemory(MemoryConnector):
    """The memory fixture served by its connector rather than from the archive."""

    name = "livememory"


def live_plugins():
    factory = Factory("livememory", MemoryOptions, LiveMemory, archived_fetch=False)
    return discover_plugins("eaief.sources") | {
        "livememory": Plugin(manifest=factory.manifest, factory=factory)
    }


@dataclass
class Setup:
    service: Sources
    ingest: Ingestion
    first: Ref
    s1: Ref
    current: Ref
    snapshot: Ref


async def ingested(w, connector="memory", plugins=None):
    await w.install(permit("*"))
    service = Sources(w.service, {}, plugins=plugins) if plugins else Sources(w.service, {})
    ingest = Ingestion(service)
    first = await activate(w, service, connector, {"records": RECORDS})
    s1 = (await ingest.run(w.request(), first)).snapshot
    return Setup(service, ingest, first, s1, first, s1)


async def head(w, source, locator=NOTICE):
    async with transaction(w.database.store, w.ctx, False) as unit:
        return await object_head(await source_data(unit), source, locator)


async def history(w, source, locator=NOTICE):
    found = await head(w, source, locator)
    async with transaction(w.database.store, w.ctx, False) as unit:
        return await (await unit.repository(InformationObject)).history(found.object_ref.id)


async def reconfigure(w, s, records):
    s.current = await s.service.configure(
        w.request(), s.current, JsonObject({"records": records}), {}
    )
    s.snapshot = (await s.ingest.run(w.request(), s.current)).snapshot


async def tombstone(w, s):
    await reconfigure(w, s, {k: v for k, v in RECORDS.items() if k != NOTICE})


async def by_request(w, s, service=None):
    target = (await head(w, s.current)).object_ref
    delete = command(w, w.ctx, m.DeleteSourceObject, target=target, reason="Withdraw.")
    assert await Holds(service or w.service).delete_source(w.request(), delete) is not None


async def outcome(call):
    try:
        return await call
    except EAIEFError as error:
        return type(error)


async def fetched(w, service, source, snapshot, locator=NOTICE):
    record = await outcome(service.fetch(w.request(), source, snapshot, locator))
    return record if isinstance(record, type) else record.raw_bytes(4096).decode()


async def page(w, service, source, snapshot):
    result = await service.discover(w.request(), source, snapshot, None, 10)
    return {r.locator: r.raw_bytes(4096).decode() for r in result.records}


async def registered(w, service, source):
    return (await service.read(w.request(), source)).configuration.unpack()["records"]


async def raw(w, s, snapshot=None):
    """The stored bytes stay: the archive entry and blob behind the earlier snapshot."""
    snapshot = snapshot or s.s1
    entry = await s.service.archive.entry(w.request(), s.current, snapshot, NOTICE)
    record = await entry.record(w.request(), snapshot, s.service.archive.blobs)
    return record.raw_bytes(4096).decode()


@pytest.mark.parametrize("deletion", ["tombstone", "request"])
async def test_deleted_revision_is_unreachable_through_earlier_snapshot(world, deletion):
    w = world
    s = await ingested(w)
    assert await fetched(w, s.service, s.first, s.s1) == FIRST
    await (tombstone if deletion == "tombstone" else by_request)(w, s)
    stored = await head(w, s.current)
    assert stored.deleted and await raw(w, s) == FIRST
    # Delivered: none of the three reads returns the withdrawn revision.
    for source in (s.first, s.current):
        assert await fetched(w, s.service, source, s.s1) is MissingRecord
    assert await page(w, s.service, s.current, s.s1) == {SIBLING: LIVE, TWIN: FIRST}
    assert await registered(w, s.service, s.first) == {SIBLING: LIVE, TWIN: FIRST}
    # Controls: the sibling and the same-digest twin in the same snapshot stay readable.
    assert await fetched(w, s.service, s.current, s.s1, SIBLING) == LIVE
    assert await fetched(w, s.service, s.current, s.s1, TWIN) == FIRST
    with pytest.raises(MissingRecord):
        await s.ingest.read(w.request(), s.current, NOTICE)


@pytest.mark.parametrize("readmitted", [FIRST, CHANGED], ids=["unchanged", "changed"])
async def test_readmission_is_readable_only_through_its_own_snapshots(world, readmitted):
    w = world
    s = await ingested(w)
    await tombstone(w, s)
    gone = s.current
    await reconfigure(w, s, RECORDS | {NOTICE: readmitted})
    objects = sorted(await history(w, s.current), key=lambda o: o.revision)
    assert [o.lifecycle_status for o in objects] == ["raw", "revoked", "raw"]
    latest = await s.ingest.read(w.request(), s.current, NOTICE)
    assert latest.provenance.snapshot == s.snapshot and latest.revision == 3
    assert await raw(w, s) == FIRST
    # The newly admitted revision is readable through its own snapshot and registration.
    assert await fetched(w, s.service, s.current, s.snapshot) == readmitted
    assert (await page(w, s.service, s.current, s.snapshot))[NOTICE] == readmitted
    assert (await registered(w, s.service, s.current))[NOTICE] == readmitted
    # The earlier snapshot never returns the earlier bytes again, even byte-identical ones.
    assert await fetched(w, s.service, s.current, s.s1) is MissingRecord
    assert NOTICE not in await page(w, s.service, s.current, s.s1)
    assert NOTICE not in await registered(w, s.service, s.first)
    assert NOTICE not in await registered(w, s.service, gone)
    # A later unchanged capture of the readmitted revision stays readable.
    await reconfigure(w, s, RECORDS | {NOTICE: readmitted, "later.txt": "A later notice."})
    assert await fetched(w, s.service, s.current, s.snapshot) == readmitted


async def test_a_revision_between_two_deletions_stays_unreachable(world):
    """245.4.3, finding C: delete, re-admit, delete, re-admit changed. The revision admitted
    between the deletions stays unreachable through fetch, discovery and registration; the latest
    re-admission is readable through its own snapshot."""
    w = world
    s = await ingested(w)
    await tombstone(w, s)
    await reconfigure(w, s, RECORDS | {NOTICE: SECOND})
    s2, middle = s.snapshot, s.current
    assert await fetched(w, s.service, middle, s2) == SECOND
    assert await page(w, s.service, middle, s2) == RECORDS | {NOTICE: SECOND}
    await by_request(w, s)
    await reconfigure(w, s, RECORDS | {NOTICE: CHANGED})
    # Raw: two deletions recorded on the head; the bytes stay in the archive.
    objects = sorted(await history(w, s.current), key=lambda o: o.revision)
    assert [o.lifecycle_status for o in objects] == ["raw", "revoked", "raw", "revoked", "raw"]
    assert (await head(w, s.current)).erased == (2, 4)
    assert await raw(w, s, s2) == SECOND
    # Delivered.
    assert await fetched(w, s.service, s.current, s.snapshot) == CHANGED
    for source in (middle, s.current):
        assert await fetched(w, s.service, source, s2) is MissingRecord
        assert await fetched(w, s.service, source, s.s1) is MissingRecord
    assert NOTICE not in await page(w, s.service, s.current, s2)
    assert NOTICE not in await registered(w, s.service, middle)
    assert await page(w, s.service, s.current, s.snapshot) == RECORDS | {NOTICE: CHANGED}


async def test_never_deleted_record_stays_readable_through_earlier_snapshot(world):
    w = world
    s = await ingested(w)
    await reconfigure(w, s, RECORDS | {SIBLING: "The sibling notice changed."})
    assert await fetched(w, s.service, s.current, s.s1, SIBLING) == LIVE
    assert (await page(w, s.service, s.current, s.s1))[SIBLING] == LIVE
    assert (await registered(w, s.service, s.first))[SIBLING] == LIVE


@pytest.mark.parametrize("state", [SourceState.SUSPENDED, SourceState.REVOKED])
async def test_an_undeleted_record_of_a_stopped_source_stays_readable(world, state):
    """Stopping a source deletes no record (244.5): the guard withholds the deleted record as
    before, and the others are re-fetched from the retained snapshot. A page of records needs a
    source in service, whatever was deleted."""
    w = world
    s = await ingested(w)
    await by_request(w, s)
    stopped = await s.service.transition(w.request(), s.current, state)
    for source in (s.first, stopped):
        assert await fetched(w, s.service, source, s.s1) is MissingRecord
        assert await fetched(w, s.service, source, s.s1, SIBLING) == LIVE
        assert await registered(w, s.service, source) == {SIBLING: LIVE, TWIN: FIRST}
        with pytest.raises(StorageConflict, match="no longer active"):
            await page(w, s.service, source, s.s1)


async def test_suppression_survives_a_restart(world):
    w = world
    s = await ingested(w)
    await tombstone(w, s)
    # A fresh engine and service over the same store: no process memory answers.
    engine = Enforcement(
        w.database.store, w.database.clock, lambda: BuiltinEngine(w.database.clock)
    )
    restarted = Sources(engine, {})
    assert await fetched(w, restarted, s.current, s.s1) is MissingRecord
    assert await page(w, restarted, s.current, s.s1) == {SIBLING: LIVE, TWIN: FIRST}
    assert NOTICE not in await registered(w, restarted, s.first)
    assert await fetched(w, restarted, s.current, s.s1, SIBLING) == LIVE


@pytest.mark.parametrize("read", ["archive-fetch", "connector-fetch", "connector-discover"])
async def test_withdrawal_between_read_and_delivery_is_not_delivered(world, monkeypatch, read):
    w = world
    if read == "archive-fetch":
        s = await ingested(w)
    else:
        s = await ingested(w, "livememory", live_plugins())
    seen: list[str] = []
    original_entry, original_page = s.service.archive.entry, s.service.archive.page

    async def entry(ctx, source, snapshot, locator):
        found = await original_entry(ctx, source, snapshot, locator)
        if locator == NOTICE and not seen:
            seen.append(
                (await found.record(ctx, snapshot, s.service.archive.blobs))
                .raw_bytes(4096)
                .decode()
            )
            await by_request(w, s)
        return found

    async def listed(ctx, source, snapshot, section, after, batch):
        rows = await original_page(ctx, source, snapshot, section, after, batch)
        if section == "source_entries" and not seen:
            seen.append(",".join(sorted(rows)))
            await by_request(w, s)
        return rows

    # Raw: the read itself returned the notice; delivered: the second look withholds it.
    if read == "connector-discover":
        monkeypatch.setattr(s.service.archive, "page", listed)
        assert await page(w, s.service, s.current, s.s1) == {SIBLING: LIVE, TWIN: FIRST}
        assert seen == [",".join(sorted(RECORDS))]
    else:
        monkeypatch.setattr(s.service.archive, "entry", entry)
        assert await fetched(w, s.service, s.current, s.s1) is MissingRecord
        assert seen == [FIRST]
    assert (await head(w, s.current)).deleted


async def test_held_object_is_read_through_hold_inspection_only(world):
    w = world
    s = await ingested(w)
    holds = Holds(w.service)
    target = (await head(w, s.current)).object_ref
    held = await holds.place(
        w.request(), command(w, w.ctx, m.PlaceHold, target=target, reason="Preserve.")
    )
    await tombstone(w, s)
    assert (await head(w, s.current)).deleted and await raw(w, s) == FIRST
    assert await fetched(w, s.service, s.current, s.s1) is MissingRecord
    assert NOTICE not in await page(w, s.service, s.current, s.s1)
    assert NOTICE not in await registered(w, s.service, s.first)
    # The preserved revision is read through hold inspection, which records the access.
    preserved = await holds.inspect(w.request(), held)
    kept = [r for r in preserved.records if isinstance(r, InformationObject)]
    assert [r.provenance.snapshot for r in kept] == [s.s1]
    assert FIRST in json.dumps(kept[0].payload.content.unpack())


async def test_withheld_revision_is_unreachable_through_earlier_snapshot(world):
    """239.5, named separately: quarantine withholds on the next read, release readmits.

    A quarantine is not a deletion (239.3.1, 245.4.1): after the release the earlier snapshot
    returns its own revision again, by the rule every read applies."""
    w = world
    await w.install(permit("*"))
    service = Sources(w.service, {})
    ingest = Ingestion(service)
    rules = {"ingestion": {"raw_bytes": 64}}
    first = await activate(w, service, "memory", {"records": RECORDS} | rules)
    s1 = (await ingest.run(w.request(), first)).snapshot
    oversized = "The kiln inspection notice now carries an attachment too large to admit here."
    later = await service.configure(
        w.request(), first, JsonObject({"records": RECORDS | {NOTICE: oversized}} | rules), {}
    )
    s2 = (await ingest.run(w.request(), later)).snapshot
    assert (await head(w, later)).withheld
    for snapshot in (s1, s2):
        assert await fetched(w, service, later, snapshot) is MissingRecord
        assert NOTICE not in await page(w, service, later, snapshot)
    assert NOTICE not in await registered(w, service, first)
    assert await fetched(w, service, later, s1, SIBLING) == LIVE
    relaxed = await service.configure(
        w.request(), later, JsonObject({"records": RECORDS | {NOTICE: oversized}}), {}
    )
    assert await ingest.release(w.request(), relaxed, s2, NOTICE)
    assert await fetched(w, service, relaxed, s2) == oversized
    assert await fetched(w, service, relaxed, s1) == RECORDS[NOTICE]


async def legacy(w, source, locator=NOTICE):
    """Store the head as a head written before deletion revisions were recorded on it."""
    async with transaction(w.database.store, w.ctx, True) as unit:
        data = await source_data(unit)
        row = await data.get("object_heads", source.id, digest(locator))
        document = dict(row.unpack())
        assert document.pop("erased") is not None
        await data.put("object_heads", source.id, digest(locator), JsonObject(document))


async def test_a_head_without_recorded_deletions_reads_every_withdrawal_as_one(world):
    """245.4.1: a head stored before deletions were recorded fails closed, and so does its next
    rewrite: a released quarantine then keeps the earlier revision unreachable."""
    w = world
    s = await ingested(w)
    oversized = "The kiln inspection notice now carries an attachment too large to admit here."
    rules = {"ingestion": {"raw_bytes": 64}}
    later = await s.service.configure(
        w.request(), s.first, JsonObject({"records": RECORDS | {NOTICE: oversized}} | rules), {}
    )
    s2 = (await s.ingest.run(w.request(), later)).snapshot
    assert (await head(w, later)).erased == ()
    await legacy(w, later)
    assert (await head(w, later)).erased is None
    relaxed = await s.service.configure(
        w.request(), later, JsonObject({"records": RECORDS | {NOTICE: oversized}}), {}
    )
    assert await s.ingest.release(w.request(), relaxed, s2, NOTICE)
    # Raw: the release rewrote the head and converted the quarantine into a recorded deletion.
    revoked = [o.revision for o in await history(w, relaxed) if o.lifecycle_status == "revoked"]
    assert (await head(w, relaxed)).erased == tuple(revoked) == (2,)
    # Delivered: the released revision is readable, the earlier one is not.
    assert await fetched(w, s.service, relaxed, s2) == oversized
    assert await fetched(w, s.service, relaxed, s.s1) is MissingRecord
    assert await fetched(w, s.service, relaxed, s.s1, SIBLING) == LIVE


async def capture(w, s, notice, sibling=LIVE, rules=RULES):
    """Register the notice and its sibling under the given intake rules and ingest them."""
    records = {NOTICE: notice, SIBLING: sibling}
    s.current = await s.service.configure(
        w.request(), s.current, JsonObject({"records": records} | rules), {}
    )
    result = await s.ingest.run(w.request(), s.current)
    s.snapshot = result.snapshot
    return s.current, s.snapshot


async def delivered(w, s, source, snapshot):
    """What the three reads deliver for the notice: fetch, page of records, registration."""
    found = await fetched(w, s.service, s.current, snapshot)
    listed = (await page(w, s.service, s.current, snapshot)).get(NOTICE)
    return (
        None if found is MissingRecord else found,
        listed,
        (await registered(w, s.service, source)).get(NOTICE),
    )


async def test_a_quarantined_capture_stays_withheld_after_a_later_clean_capture(world):
    """251.2, finding Q1: s1 accepted, s2 quarantined and not released, s3 clean. The bytes
    captured at s2 are withheld from every read until s2 is released, also through a later
    snapshot that holds them unchanged; s1 and s3 are served throughout."""
    w = world
    s = await ingested(w)
    r2, s2 = await capture(w, s, OVERSIZED)
    # The notice is unchanged here, so this snapshot has no quarantine record of its own.
    r2b, s2b = await capture(w, s, OVERSIZED, sibling="The sibling notice changed.")
    r3, s3 = await capture(w, s, CHANGED)
    # Raw: the record is unreleased, the bytes are stored, no deletion is recorded.
    assert not (await s.ingest.quarantine(w.request(), s.current, s2, NOTICE)).released
    assert await outcome(s.ingest.quarantine(w.request(), s.current, s2b, NOTICE)) is MissingRecord
    assert [await raw(w, s, x) for x in (s2, s2b)] == [OVERSIZED] * 2
    objects = sorted(await history(w, s.current), key=lambda o: o.revision)
    assert [o.lifecycle_status for o in objects] == ["raw", "revoked", "raw"]
    assert (await head(w, s.current)).erased == ()
    # Delivered: nothing of the quarantined bytes; the accepted captures are served.
    assert await delivered(w, s, r2, s2) == (None,) * 3
    assert await delivered(w, s, r2b, s2b) == (None,) * 3
    assert await delivered(w, s, s.first, s.s1) == (FIRST,) * 3
    assert await delivered(w, s, r3, s3) == (CHANGED,) * 3
    assert await fetched(w, s.service, s.current, s2, SIBLING) == LIVE
    # The same bytes accepted later under relaxed rules do not release the earlier capture.
    r4, s4 = await capture(w, s, OVERSIZED, rules={})
    assert await delivered(w, s, r4, s4) == (OVERSIZED,) * 3
    assert await delivered(w, s, r2, s2) == (None,) * 3
    # Control: the release delivers s2, and s2b with it; the others are unchanged.
    assert await s.ingest.release(w.request(), s.current, s2, NOTICE)
    assert (await s.ingest.quarantine(w.request(), s.current, s2, NOTICE)).released
    assert await delivered(w, s, r2, s2) == (OVERSIZED,) * 3
    assert await delivered(w, s, r2b, s2b) == (OVERSIZED,) * 3
    assert await delivered(w, s, s.first, s.s1) == (FIRST,) * 3
    assert await delivered(w, s, r3, s3) == (CHANGED,) * 3


async def test_registrations_around_a_quarantined_capture_are_withheld_with_it(world):
    """251.2: a state change registers the same inputs again without a capture of its own. Such a
    registration follows the capture of its own value, before or after it."""
    w = world
    s = await ingested(w)

    async def move(state):
        s.current = await s.service.transition(w.request(), s.current, state)
        return s.current

    async def value(source):
        return (await registered(w, s.service, source)).get(NOTICE)

    held = [
        await s.service.configure(
            w.request(),
            s.current,
            JsonObject({"records": {NOTICE: OVERSIZED, SIBLING: LIVE}} | RULES),
            {},
        )
    ]
    s.current = held[0]
    accepted = [s.first]
    held += [await move(SourceState.DEGRADED), await move(SourceState.ACTIVE)]
    s2 = (await s.ingest.run(w.request(), s.current)).snapshot
    held += [await move(SourceState.DEGRADED), await move(SourceState.ACTIVE)]
    # Registered between the two captures and never captured: no record holds this text.
    between = {"records": {NOTICE: SECOND, SIBLING: LIVE}}
    s.current = await s.service.configure(w.request(), s.current, JsonObject(between), {})
    accepted.append(s.current)
    accepted.append((await capture(w, s, CHANGED))[0])
    accepted += [await move(SourceState.DEGRADED), await move(SourceState.ACTIVE)]
    assert not (await s.ingest.quarantine(w.request(), s.current, s2, NOTICE)).released
    assert [await value(r) for r in held] == [None] * 5
    assert [await value(r) for r in accepted] == [FIRST, SECOND, CHANGED, CHANGED, CHANGED]
    assert (await registered(w, s.service, held[0]))[SIBLING] == LIVE


async def test_a_readmitted_head_without_recorded_deletions_keeps_the_deleted_revision(world):
    """251.2, gap A3: a live head stored before deletions were recorded is not read as one
    without deletions, before any rewrite of it."""
    w = world
    s = await ingested(w)
    await tombstone(w, s)
    await reconfigure(w, s, RECORDS | {NOTICE: SECOND})
    assert await delivered(w, s, s.current, s.snapshot) == (SECOND,) * 3
    await legacy(w, s.current)
    stored = await head(w, s.current)
    assert stored.erased is None and not stored.deleted and await raw(w, s) == FIRST
    assert await delivered(w, s, s.first, s.s1) == (None,) * 3
    assert await delivered(w, s, s.current, s.snapshot) == (SECOND,) * 3


async def test_a_quarantine_and_its_release_keep_the_recorded_deletions(world):
    """251.2, gap A6: a deleted revision stays unreachable after a later quarantine of the
    re-admitted object and its release."""
    w = world
    s = await ingested(w)
    await tombstone(w, s)
    middle, s2 = await capture(w, s, SECOND)
    later, s3 = await capture(w, s, OVERSIZED)
    withheld = await head(w, s.current)
    assert withheld.withheld and withheld.erased == (2,)
    relaxed = JsonObject({"records": {NOTICE: OVERSIZED, SIBLING: LIVE}})
    s.current = await s.service.configure(w.request(), s.current, relaxed, {})
    assert await s.ingest.release(w.request(), s.current, s3, NOTICE)
    assert (await head(w, s.current)).erased == (2,) and await raw(w, s) == FIRST
    assert await delivered(w, s, s.first, s.s1) == (None,) * 3
    assert await delivered(w, s, middle, s2) == (SECOND,) * 3
    assert await delivered(w, s, later, s3) == (OVERSIZED,) * 3


async def test_a_type_migration_keeps_the_recorded_deletions(world):
    """251.2, gap A8: migrating the re-admitted object to another payload type writes its head
    again; the deleted revision stays unreachable."""
    w = world
    s = await ingested(w)
    await tombstone(w, s)
    await reconfigure(w, s, RECORDS | {NOTICE: SECOND})
    before = await head(w, s.current)
    types, target = TypeRegistry(w.service), key(w, "indexed-document")
    await types.register(w.request(), target, schema({"format": "string"}, ["format"]))
    plan = mapping(
        {"op": "drop", "field": "segments"},
        {"op": "rename", "from": "media_type", "to": "format"},
    )
    migration = await types.register_migration(w.request(), key(w, SOURCE_DOCUMENT), target, plan)
    (moved,) = await types.apply(w.request(), migration, (before.object_ref,))
    after = await head(w, s.current)
    assert after.object_ref.revision == moved.revision == before.object_ref.revision + 1
    assert after.erased == before.erased == (2,) and await raw(w, s) == FIRST
    assert await delivered(w, s, s.first, s.s1) == (None,) * 3
    assert await delivered(w, s, s.current, s.snapshot) == (SECOND,) * 3


@pytest.mark.parametrize("later", ["unchanged", "changed", "returned"])
async def test_local_deletion_while_the_file_stays_at_its_source(world, later):
    """236.7 item 3: only a change at the source, or a disappearance and return, readmits."""
    w = world
    s = await ingested(w)
    await by_request(w, s)
    before = len(await history(w, s.current))
    # The file is still at the source: an unchanged capture keeps it withdrawn.
    await reconfigure(w, s, RECORDS | {"later.txt": "A later notice."})
    assert (await head(w, s.current)).deleted
    assert len(await history(w, s.current)) == before
    with pytest.raises(MissingRecord):
        await s.ingest.read(w.request(), s.current, NOTICE)
    assert await fetched(w, s.service, s.current, s.snapshot) is MissingRecord
    if later == "unchanged":
        return
    if later == "returned":
        await tombstone(w, s)
        assert len(await history(w, s.current)) == before
        await reconfigure(w, s, RECORDS)
        expected = FIRST
    else:
        await reconfigure(w, s, RECORDS | {NOTICE: CHANGED})
        expected = CHANGED
    objects = sorted(await history(w, s.current), key=lambda o: o.revision)
    assert [o.lifecycle_status for o in objects] == ["raw", "revoked", "raw"]
    admitted = await s.ingest.read(w.request(), s.current, NOTICE)
    assert admitted.provenance.snapshot == s.snapshot and admitted.revision == 3
    assert await fetched(w, s.service, s.current, s.snapshot) == expected
    # No earlier revision comes back into use through its own snapshot or registration.
    assert await fetched(w, s.service, s.current, s.s1) is MissingRecord
    assert NOTICE not in await page(w, s.service, s.current, s.s1)
    assert NOTICE not in await registered(w, s.service, s.first)
    assert await raw(w, s) == FIRST


async def model_file(w, folder, name="context.json"):
    row = {
        "subjects": ["sample-count"],
        "predicate": "definition",
        "status": "final",
        "conclusion": {"terms": ["sample count"]},
        "valid_from": w.world.database.clock.now().isoformat(),
    }
    document = {"version": 1, "definitions": [row], "relations": []}
    (folder / name).write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize("deletion", ["request", "removed", "none"])
async def test_a_deleted_semantic_model_is_not_imported(world, tmp_path, deletion):
    """245.4.2, finding B: importing a semantic model whose object is deleted is refused, also
    while the file stays unchanged at its source. Control: an undeleted unchanged file imports."""
    w = await Workshop(world).install()
    folder = tmp_path / "local-context"
    folder.mkdir()
    await model_file(w, folder)
    source = await local_source(w, folder, ["sample-count"], ["definition"])
    imported = await w.catalogue.import_semantic_model(world.request(), source, "context.json")
    assert imported.unpack() == {"accepted": True, "definitions": 1, "relations": 0}
    if deletion == "request":
        target = (await head(world, source, "context.json")).object_ref
        delete = command(world, world.ctx, m.DeleteSourceObject, target=target, reason="Withdraw.")
        assert await Holds(world.service).delete_source(world.request(), delete) is not None
    elif deletion == "removed":
        (folder / "context.json").unlink()
    w.later()
    again = await outcome(
        w.catalogue.import_semantic_model(world.request(), source, "context.json")
    )
    stored = await head(world, source, "context.json")
    if deletion == "none":
        assert not stored.deleted and stored.object_ref.revision == 1
        assert again.unpack() == imported.unpack()
        return
    # Raw: the head is the withdrawal; delivered: the import is refused.
    assert stored.deleted and stored.object_ref.revision == 2
    assert again is InvalidValue
