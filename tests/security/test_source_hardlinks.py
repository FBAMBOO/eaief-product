"""File link policy at capture, persisted intake and revision delivery."""

import base64
import errno
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from eaief.adapters.storage.schema import outbox
from eaief.kernel.errors import ConfigurationError, InvalidValue, MissingRecord
from eaief.ports import transaction
from eaief.services.sources import Ingestion, Sources
from tests.integration.test_quarantine_publication import SIBLING, SUBJECT, compare, setup
from tests.integration.test_source_manifest import activate, address, stored
from tests.policy.examples import permit
from tests.sources.connectors import binding, plugin
from tests.sources.intake import rows

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.security,
    pytest.mark.ac("WP05-A4"),
    pytest.mark.case("filesystem-link-count"),
]


def link_file(original, second):
    try:
        second.hardlink_to(original)
    except NotImplementedError:
        pytest.skip("This platform cannot create hard links.")
    except OSError as error:
        if error.errno not in {errno.EPERM, errno.EACCES, errno.ENOSYS, errno.ENOTSUP, errno.EXDEV}:
            raise
        pytest.skip(f"The fixture filesystem cannot create a hard link ({error.strerror}).")


async def test_link_refusal_reads_no_bytes_and_delivers_ordinary_sibling(
    world, tmp_path, monkeypatch
):
    root = tmp_path / "registered"
    root.mkdir()
    outside = tmp_path / "second-name.txt"
    marker = b"Synthetic sample outside the registered directory."
    outside.write_bytes(marker)
    link_file(outside, root / "shared.txt")
    ordinary = b"Ordinary notice."
    (root / SIBLING).write_bytes(ordinary)

    # Trap any attempted read of the fixture inode before it can supply bytes.
    fdopen = os.fdopen
    identity = outside.stat()
    blocked_read = Mock(side_effect=AssertionError("Attempted to read a multiply-linked fixture."))

    def guard(fd, *args, **kwargs):
        stream = fdopen(fd, *args, **kwargs)
        if os.path.samestat(os.fstat(fd), identity):
            stream.read = blocked_read
        return stream

    monkeypatch.setattr(os, "fdopen", guard)
    await world.install(permit("*"))
    intake = Ingestion(Sources(world.service, {}))
    source = await activate(world, intake.sources, "filesystem", {"root": str(root)})
    run = await intake.run(world.request(), source)
    blocked_read.assert_not_called()
    record = await intake.sources.fetch(world.request(), source, run.snapshot, "shared.txt")
    assert (record.content, record.refusal.reason, record.refusal.content_digest) == (
        "",
        "multiple_links",
        None,
    )
    with pytest.raises(InvalidValue, match="multiple_links"):
        record.raw_bytes(128)
    item = await intake.quarantine(world.request(), source, run.snapshot, "shared.txt")
    assert (item.reason, item.observed_size, item.content_digest) == (
        "multiple_links",
        len(marker),
        None,
    )
    with pytest.raises(MissingRecord):
        await intake.read(world.request(), source, "shared.txt")
    assert (
        await intake.read(world.request(), source, SIBLING)
    ).provenance.content_digest == address(ordinary)
    assert (await intake.sources.fetch(world.request(), source, run.snapshot, SIBLING)).raw_bytes(
        128
    ) == ordinary
    assert {row["document"] for row in await stored(world, "source_blobs")} == {ordinary}
    histories, _, notices = await rows(world)
    assert set(histories) == {SIBLING} and len(notices) == 1
    async with transaction(world.database.store, world.ctx, False) as unit:
        wires = list((await unit.scope.db.execute(select(outbox.c.wire))).scalars())
    for table in ("source_views", "source_entries", "source_quarantine"):
        wires.extend(row["document"] for row in await stored(world, table))
    for wire in wires:
        assert all(
            value not in bytes(wire)
            for value in (marker, base64.b64encode(marker), address(marker).encode())
        )


async def test_link_option_accepts_stable_files_and_keeps_size_limit(world, tmp_path):
    root = tmp_path / "registered"
    root.mkdir()
    first = root / "first.txt"
    first.write_bytes(b"Sample")
    link_file(first, root / "second.txt")
    (root / "large.txt").write_bytes(b"Oversized sample")
    link_file(root / "large.txt", root / "large-copy.txt")
    bound = binding(world)
    options = {"root": str(root), "max_record_bytes": 6}
    with pytest.raises(ConfigurationError):
        plugin("filesystem", options | {"allow_hardlinks": "true"}, bound)
    default = await plugin("filesystem", options, bound).capture(world.ctx, None)
    assert default.items["large.txt"].refusal.reason == "multiple_links"
    opted_in = plugin("filesystem", options | {"allow_hardlinks": True}, bound)
    capture = await opted_in.capture(world.ctx, None)
    assert set(capture.items) == {"first.txt", "second.txt", "large.txt", "large-copy.txt"}
    assert capture.blobs == {address(b"Sample"): b"Sample"}
    for name in ("first.txt", "second.txt"):
        assert capture.items[name].refusal is None and capture.items[
            name
        ].content_digest == address(b"Sample")
    for name in ("large.txt", "large-copy.txt"):
        assert (
            capture.items[name].refusal.reason == "oversized"
            and capture.items[name].content_digest is None
        )


@pytest.mark.parametrize(
    ("stage", "allow", "reason"),
    [
        ("opened", False, "multiple_links"),
        ("end", False, "multiple_links"),
        ("end", True, "changed"),
    ],
)
async def test_link_count_is_checked_on_the_open_descriptor(
    world, tmp_path, monkeypatch, stage, allow, reason
):
    root = tmp_path / "registered"
    root.mkdir()
    path = root / "sample.txt"
    path.write_bytes(b"Sample")
    options = {"root": str(root)}
    if allow:
        options["allow_hardlinks"] = True
    adapter = plugin("filesystem", options, binding(world))
    actual_stat = os.fstat
    identity = path.stat()
    calls = 0

    def observed_stat(fd):
        nonlocal calls
        value = actual_stat(fd)
        if os.path.samestat(value, identity):
            calls += 1
            if stage == "opened" or calls == 2:
                # Change only the reported link count, even on a coarse timestamp filesystem.
                return SimpleNamespace(
                    st_dev=value.st_dev,
                    st_ino=value.st_ino,
                    st_mode=value.st_mode,
                    st_size=value.st_size,
                    st_mtime_ns=value.st_mtime_ns,
                    st_ctime_ns=value.st_ctime_ns,
                    st_nlink=2,
                )
        return value

    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", observed_stat)
        capture = await adapter.capture(world.ctx, None)
    entry = capture.items[path.name]
    assert entry.refusal.reason == reason and entry.content_digest is None and not capture.blobs
    assert calls == (1 if stage == "opened" else 2)
    assert (await adapter.capture(world.ctx, None)).blobs == {address(b"Sample"): b"Sample"}


async def test_link_added_then_removed_withdraws_and_restores_the_same_object(world, tmp_path):
    intake, source, path = await setup(world, tmp_path)
    second = tmp_path / "extra-name.json"
    link_file(path, second)
    run = await intake.run(world.request(), source)
    item = await intake.quarantine(world.request(), source, run.snapshot, SUBJECT)
    assert (item.reason, item.content_digest) == ("multiple_links", None)
    history = await compare(world, intake, source, {SIBLING}, 2)
    assert history[-1][0].lifecycle_status == "revoked" and item.reason in history[-1][1]
    second.unlink()
    await intake.run(world.request(), source)
    history = await compare(world, intake, source, {SUBJECT, SIBLING}, 3)
    assert history[-1][0].provenance.content_digest == history[0][0].provenance.content_digest
    assert history[-1][0].lifecycle_status == "raw"
