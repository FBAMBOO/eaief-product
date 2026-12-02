import importlib.util
import io
import secrets
import zipfile
from dataclasses import replace

import pytest

from eaief.adapters.sources.local import MemoryConnector
from eaief.kernel.errors import DeliveryFailed, MissingRecord
from eaief.kernel.source_errors import SourceRefused, SourceRule
from eaief.model import JsonObject, Snapshot, SourcePage, SourceRecord
from eaief.services.sources import Ingestion, Sources
from tests.integration.test_source_manifest import activate, address, stored
from tests.policy.examples import permit
from tests.security.test_source_boundaries import audits
from tests.security.test_source_http import PUBLIC, Route, response
from tests.sources.connectors import Provider, wire_page
from tests.sources.documents import office
from tests.sources.intake import rows

pytestmark = [
    pytest.mark.security,
    pytest.mark.anyio,
    pytest.mark.ac("WP05-A4"),
    pytest.mark.case("ingestion-port-boundary"),
]


async def test_manifest_scope_and_classification_reject_forgery_and_preserve_untrusted_text(
    world, monkeypatch
):
    await world.install(permit("*"))
    sources = Sources(world.service, {})
    target = await activate(
        world,
        sources,
        "memory",
        {"records": {"notice.txt": "{{ordinary text}}", "private.txt": "Restricted notice."}},
    )
    capture = MemoryConnector.capture

    async def classified(self, ctx, previous):
        part = await capture(self, ctx, previous)
        entry = part.items["private.txt"]
        part.items["private.txt"] = replace(
            entry, metadata=JsonObject({"classification": "restricted"})
        )
        return part

    monkeypatch.setattr(MemoryConnector, "capture", classified)
    feed = MemoryConnector.change_feed

    async def polluted(self, ctx, cursor, limit):
        page = await feed(self, ctx, cursor, limit)
        sample = page.records[0]
        fields = sample.model_dump() | {"snapshot": sample.snapshot}
        foreign = SourceRecord(**(fields | {"tenant": world.service.ids.new("ten")}))
        forged = SourceRecord(**(fields | {"source": world.target("source", "src")}))
        changed = SourceRecord(
            **(fields | {"content": "Altered bytes", "content_encoding": "utf-8"})
        )
        malformed = SourceRecord.model_construct(**(dict(sample) | {"source": "wrong"}))
        return SourcePage(records=(foreign, forged, changed, malformed, *page.records))

    monkeypatch.setattr(MemoryConnector, "change_feed", polluted)
    intake = Ingestion(sources)
    run = await intake.run(world.request(), target)
    history, _, events = await rows(world)
    assert set(history) == {"notice.txt"} and len(events) == 1
    assert history["notice.txt"][0].payload.content.unpack()["segments"] == [
        {"locator": "line:1", "text": "{{ordinary text}}", "trust": "untrusted"}
    ]
    denials = [
        a for a in await audits(world) if a.outcome == "deny" and a.action == "source.ingest"
    ]
    assert len(denials) == 4 and all(
        a.details.unpack()["rules"] == ["source.record.identity"] for a in denials
    )
    item = await intake.quarantine(world.request(), target, run.snapshot, "private.txt")
    assert item.reason == "classification" and item.content_digest == address(b"Restricted notice.")
    assert not await intake.release(world.request(), target, run.snapshot, "private.txt")
    standing = (await sources.read(world.request(), target)).source
    target = await sources.assign(world.request(), target, standing.authority, "restricted")
    assert await intake.release(world.request(), target, run.snapshot, "private.txt")
    assert (
        await intake.read(world.request(), target, "private.txt")
    ).classification == "restricted"


async def test_raw_expanded_and_unreadable_inputs_do_not_hide_supported_neighbours(world, tmp_path):
    await world.install(permit("*"))
    root = tmp_path / "collection"
    root.mkdir()
    small = office("docx")
    with io.BytesIO() as buffer:
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("part.xml", b"x" * 16_385)
        large = buffer.getvalue()
    values = {
        "bad.docx": large,
        "valid.docx": small,
        "large.txt": b"x" * 8193,
        "too-big.txt": b"x" * 4097,
        "bad.txt": bytes([255]),
        "small.txt": b"Allowed neighbour.",
    }
    for key, body in values.items():
        (root / key).write_bytes(body)
    assert len(large) < 4096 and len(small) < 4096
    sources = Sources(world.service, {})
    target = await activate(
        world,
        sources,
        "filesystem",
        {
            "root": str(root),
            "max_record_bytes": 8192,
            "ingestion": {"raw_bytes": 4096, "expanded_bytes": 16384},
        },
    )
    intake = Ingestion(sources, batch_size=2)
    run = await intake.run(world.request(), target)
    for key, reason, digest in [
        ("bad.docx", "expanded_size", address(large)),
        ("large.txt", "oversized", None),
        ("too-big.txt", "oversized", address(values["too-big.txt"])),
        ("bad.txt", "undecodable", address(values["bad.txt"])),
    ]:
        item = await intake.quarantine(world.request(), target, run.snapshot, key)
        assert (item.reason, item.content_digest, item.observed_size) == (
            reason,
            digest,
            len(values[key]),
        )
        with pytest.raises(MissingRecord):
            await intake.read(world.request(), target, key)
    assert values["large.txt"] not in {
        row["document"] for row in await stored(world, "source_blobs")
    }
    assert (
        await intake.read(world.request(), target, "small.txt")
    ).provenance.content_digest == address(values["small.txt"])
    if importlib.util.find_spec("defusedxml"):
        assert (
            await intake.read(world.request(), target, "valid.docx")
        ).provenance.content_digest == address(small)
    else:
        assert (
            await intake.quarantine(world.request(), target, run.snapshot, "valid.docx")
        ).reason == "parser_unavailable"


async def test_destination_refusal_is_audited_once_without_retry(world, monkeypatch):
    await world.install(permit("*"))
    route = Route(monkeypatch)
    monkeypatch.setattr("eaief.adapters.http._resolve", route.resolve)
    route.answers = [(PUBLIC,), (PUBLIC,), ("127.0.0.1",), (PUBLIC,)]
    route.replies = [response(wire_page({"note.txt": "Ordinary."})) for _ in range(3)]
    sources = Sources(world.service, {})
    target = await activate(
        world,
        sources,
        "http",
        {"url": "https://workshop.invalid/notices", "allow_hosts": ["workshop.invalid"]},
    )
    intake = Ingestion(sources, transport_attempts=3)
    with pytest.raises(SourceRefused) as failure:
        await intake.run(world.request(), target)
    assert failure.value.rule == SourceRule.ADDRESS
    assert len(route.resolved) == 3 and len(route.dials) == 2
    assert [
        a.details.unpack()["rules"]
        for a in await audits(world)
        if a.action == "source.ingest" and a.outcome == "deny"
    ] == [[SourceRule.ADDRESS.value]]
    assert not (await rows(world))[0]
    await intake.run(world.request(), target)
    assert len(route.dials) == 3 and set((await rows(world))[0]) == {"note.txt"}


async def test_run_error_drops_secret_from_exception_chain_storage_and_logs(
    world, monkeypatch, caplog
):
    await world.install(permit("*"))
    marker = secrets.token_hex(18)
    provider = Provider(marker)
    sources = Sources(world.service, {"fixture": provider})
    target = await activate(
        world,
        sources,
        "memory",
        {"records": {"note.txt": "Ordinary."}},
        {"upstream": "secret://fixture/reader"},
    )

    async def failed(self, ctx, cursor, limit):
        raise DeliveryFailed(await self.binding.secret("upstream"))

    intake = Ingestion(sources, transport_attempts=2)
    with monkeypatch.context() as patch:
        patch.setattr(MemoryConnector, "change_feed", failed)
        with pytest.raises(DeliveryFailed) as failure:
            await intake.run(world.request(), target)
    assert len(provider.calls) == 2 and failure.value.__context__ is None
    visible = [
        repr(failure.value),
        str(failure.value.problem_details()),
        caplog.text,
        repr(await audits(world)),
        repr(await stored(world, "ingestion_runs")),
        repr(await stored(world, "source_settings")),
    ]
    assert all(marker not in text for text in visible)
    target = await sources.current(world.request(), target)
    result = await intake.run(world.request(), target)
    assert set((await rows(world))[0]) == {"note.txt"} and result.source.revision > target.revision


async def test_pin_must_be_published_by_this_source_before_committing_its_cursor(
    world, monkeypatch
):
    await world.install(permit("*"))
    sources = Sources(world.service, {})
    target = await activate(world, sources, "memory", {"records": {"z.txt": "Supported"}})

    async def unpublished(self, ctx):
        now = world.database.clock.now()
        return Snapshot(
            id=world.service.ids.new("snp"),
            revision=1,
            created_at=now,
            created_by=ctx.principal,
            tenant=ctx.tenant,
            source=target,
            version="unpublished",
            observed_at=now,
        )

    async def empty(self, ctx, position, limit):
        return SourcePage(records=())

    async def removed(self, ctx, position, limit):
        return ()

    intake = Ingestion(sources)
    with monkeypatch.context() as patch:
        patch.setattr(MemoryConnector, "snapshot", unpublished)
        patch.setattr(MemoryConnector, "change_feed", empty)
        patch.setattr(MemoryConnector, "tombstones", removed)
        with pytest.raises(SourceRefused) as error:
            await intake.run(world.request(), target)
    assert error.value.rule == SourceRule.IDENTITY
    assert not await stored(world, "ingestion_cursors") and not (await rows(world))[0]
    assert any(
        a.action == "source.ingest" and a.details.unpack()["rules"] == [SourceRule.IDENTITY.value]
        for a in await audits(world)
    )
    await intake.run(world.request(), target)
    assert set((await rows(world))[0]) == {"z.txt"}
