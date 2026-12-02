"""Synthetic records and independent parser witnesses for contract and security tests."""

import importlib.util
import os
from functools import cache

import pytest

from eaief.kernel.clock import SystemClock
from eaief.kernel.ids import IdGenerator
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import SourceRecord, TextSegment
from eaief.ports.testing import ParserExample
from tests.sources.documents import office, pdf
from tests.storage.examples import context


@cache
def parsers():
    """Discover installed registrations once for repeated property examples."""
    return discover_plugins("eaief.parsers")


CTX = context()
SNAP = Ref("other_registered", IdGenerator(SystemClock()).new("snp"), 1, CTX.tenant)
CASES = {
    "text": ("text/plain", b"First\r\nSecond", (("line:1", "First"), ("line:2", "Second"))),
    "markdown": ("text/markdown", b"# First\n", (("line:1", "# First"),)),
    "html": (
        "text/html",
        b"<p>Seal&amp;pack</p><script>omit</script><style>.omit{}</style>",
        (("chars:3:7", "Seal"), ("chars:7:12", "&"), ("chars:12:16", "pack")),
    ),
    "csv": (
        "text/csv",
        b'"=1+1","Field, value"',
        (("cell:1:1", "=1+1"), ("cell:1:2", "Field, value")),
    ),
    "json": (
        "application/json",
        b'{"a/b":[1.20,true]}',
        (("json:/a~1b/0", "1.20"), ("json:/a~1b/1", "true")),
    ),
    "jsonl": (
        "application/x-ndjson",
        b'"first"\r\nnull\n',
        (("line:1/json:", "first"), ("line:2/json:", "null")),
    ),
    "pdf": ("application/pdf", pdf(), (("page:1", "Sealed sample"),)),
    "docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        office("docx"),
        (("word/document.xml#text:1", "Sealed sample"),),
    ),
    "pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        office("pptx"),
        (("ppt/slides/slide1.xml#text:1", "Sealed sample"),),
    ),
    "xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        office("xlsx"),
        (
            ("xl/worksheets/sheet1.xml#cell:A1", "Sealed sample"),
            ("xl/worksheets/sheet1.xml#cell:B1", "=1+1"),
        ),
    ),
}


def available(name):
    lib = {"pdf": "pypdf", "docx": "defusedxml", "pptx": "defusedxml", "xlsx": "defusedxml"}.get(
        name
    )
    if lib and importlib.util.find_spec(lib) is None:
        if os.environ.get("EAIEF_TEST_REQUIRE_DOCS") == "1":
            pytest.fail("The docs verification job requires both document libraries.")
        pytest.skip(f"Install the docs extra for the {name} parser.")


def record(media, raw):
    return SourceRecord.from_bytes(
        locator="observation", snapshot=SNAP, media_type=media, raw=raw, acl=()
    )


def example(name):
    media, raw, expected = CASES[name]
    return ParserExample(
        record(media, raw),
        tuple(TextSegment(locator=k, text=v) for k, v in expected),
        record(media, b"\xff"),
        record("application/octet-stream", b"x"),
    )
