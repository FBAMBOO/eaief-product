"""Raw inspection distinguishes declared content findings, faults and cancellation."""

import asyncio
import errno
import io
import struct
import zipfile

import pytest

from eaief.adapters.parsers import documents as binary
from eaief.adapters.parsers.core import ParseLimits
from eaief.kernel.errors import (
    AuthenticationFailed,
    DeliveryFailed,
    InvalidValue,
    MissingRecord,
    OperationTimeout,
    PolicyDenied,
    SecretUnavailable,
    StorageBusy,
    StorageConflict,
    StorageError,
    StorageIntegrity,
)
from eaief.kernel.source_errors import DestinationRefused, InvalidDestination, SourceRule
from eaief.ports.source_manifest import ManifestEntry, byte_address
from eaief.services.sources.documents import Documents, IntakeRules
from tests.sources.examples import CTX, parsers, record

pytestmark = [
    pytest.mark.unit,
    pytest.mark.ac("WP05-A4"),
    pytest.mark.case("parser-fault-classification"),
]


@pytest.mark.parametrize(
    "error",
    [
        StorageError(),
        MissingRecord(),
        StorageBusy(),
        StorageConflict(),
        StorageIntegrity(),
        DeliveryFailed(),
        DestinationRefused(SourceRule.ADDRESS),
        InvalidDestination(SourceRule.SCHEME),
        OperationTimeout(),
        SecretUnavailable(),
        PolicyDenied(),
        AuthenticationFailed(),
        MemoryError(),
        RecursionError(),
        TimeoutError(),
        OSError(errno.ENOSPC, "No space"),
        asyncio.CancelledError(),
    ],
    ids=lambda error: type(error).__name__,
)
def test_operational_inspection_errors_escape_intact(monkeypatch, error):
    documents = Documents(IntakeRules(), parsers())
    raw = b"Ordinary text"
    source = record("text/plain", raw)
    entry = ManifestEntry(source.locator, source.media_type, len(raw), byte_address(raw))

    async def fail(ctx, media_type):
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(documents.parsers["text/plain"], "supports", fail)
        with pytest.raises(type(error)) as caught:
            asyncio.run(documents.inspect(CTX, source, entry, "public", frozenset({"public"})))
    assert caught.value is error
    control = asyncio.run(documents.inspect(CTX, source, entry, "public", frozenset({"public"})))
    assert (
        control.reason is None
        and control.payload.content.unpack()["segments"][0]["text"] == "Ordinary text"
    )


@pytest.mark.parametrize("fault", [StorageIntegrity, MemoryError, RecursionError, RuntimeError])
def test_binary_reader_preserves_operational_and_unexpected_errors(monkeypatch, fault):
    def fail(*args):
        raise fault("Synthetic reader fault.")

    monkeypatch.setattr(binary, "_pdf", fail)
    with pytest.raises(fault):
        tuple(binary.binary_segments("pdf", b"Sample", ParseLimits()))


def test_invalid_compressed_members_are_content_errors():
    methods = [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA]
    if hasattr(zipfile, "ZIP_ZSTANDARD"):
        methods.append(zipfile.ZIP_ZSTANDARD)
    for method in methods:
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", compression=method) as package:
            package.writestr("sample", b"Ordinary package member.")
        with zipfile.ZipFile(archive) as package:
            assert package.read("sample") == b"Ordinary package member."
        damaged = bytearray(archive.getvalue())
        name_size, extra_size = struct.unpack_from("<HH", damaged, 26)
        start = 30 + name_size + extra_size
        damaged[start : start + 4] = b"Oops"
        with pytest.raises(InvalidValue):
            tuple(binary.binary_segments("docx", bytes(damaged), ParseLimits()))
