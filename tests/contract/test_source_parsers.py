"""Behaviour of all installed parser registrations, including author-facing negative controls."""

import asyncio
import base64
import csv
import html
import io
import json
from dataclasses import replace
from importlib import import_module

import pytest
from hypothesis import example as hypothesis_example
from hypothesis import given
from hypothesis import strategies as st

from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.plugins import discover_plugins
from eaief.model import SourceRecord, TextSegment
from eaief.ports.testing import parser_kit
from tests.sources.documents import cited_text, office, pdf
from tests.sources.examples import CASES, CTX, available, example, parsers, record
from tests.storage.examples import context

pytestmark = [pytest.mark.contract, pytest.mark.ac("WP05-A1"), pytest.mark.case("parser-behaviour")]


@pytest.mark.parametrize("name", list(CASES))
def test_registered_parser_matches_original_and_recovers(name):
    available(name)
    plugin = discover_plugins("eaief.parsers")[name]
    assert plugin.manifest.port == "Parser"
    asyncio.run(parser_kit.check_behaviour(plugin.factory({}), CTX, example(name)))


def test_wrong_parser_fails_kit_with_valid_plugin_control():
    adapter = discover_plugins("eaief.parsers")["text"].factory({})
    ex = example("text")

    class Wrong:
        supports = adapter.supports

        async def parse(self, context, record):
            return ()

    with pytest.raises(InvalidValue, match="should be refused"):
        asyncio.run(parser_kit.check_behaviour(Wrong(), CTX, ex))

    class WrongDeclaration:
        parse = adapter.parse

        def __init__(self, supported):
            self.supported = supported

        async def supports(self, context, media_type):
            return self.supported

    for status, error in ((False, "rejected the supported"), (True, "accepted the unsupported")):
        with pytest.raises(InvalidValue, match=error):
            asyncio.run(parser_kit.check_behaviour(WrongDeclaration(status), CTX, ex))
    for bad, message in [
        (replace(ex, expected=()), "uniquely"),
        (replace(ex, malformed=ex.unsupported), "supported media"),
        (replace(ex, expected=(TextSegment(locator="other", text="Other"),)), "different text"),
    ]:
        with pytest.raises(InvalidValue, match=message):
            asyncio.run(parser_kit.check_behaviour(adapter, CTX, bad))
    asyncio.run(parser_kit.check_behaviour(adapter, CTX, ex))


def test_original_utf8_wire_and_binary_round_trip_and_bounds():
    base = record("text/plain", b"").model_dump(mode="json")
    base.pop("content_encoding")
    base["content"] = "café"
    assert SourceRecord.model_validate_json(json.dumps(base)).raw_bytes(5) == "café".encode()
    r = record("application/octet-stream", b"\xff")
    assert SourceRecord.model_validate_json(r.model_dump_json()).raw_bytes(1) == b"\xff"
    for bad in ("/x==", "invalid bytes", "Zg==\n"):
        with pytest.raises(InvalidValue):
            r.model_copy(update={"content": bad}).raw_bytes(100)
    for maximum in (-1, 0):
        with pytest.raises(InvalidValue):
            r.raw_bytes(maximum)
    with pytest.raises(InvalidValue):
        TextSegment.model_validate({"locator": "line:1", "text": "value", "trust": "trusted"})
    assert TextSegment(locator="line:1", text="value").trust == "untrusted"


def test_parser_limits_charset_csv_and_tenant_controls():
    plugins = discover_plugins("eaief.parsers")
    for name, cfg in [("text", {"depth": 0}), ("csv", {"delimiter": "xx"}), ("json", {"extra": 1})]:
        with pytest.raises(ConfigurationError):
            plugins[name].factory(cfg)
    cases = [
        ("text", {"raw_bytes": 2}, "text/plain", b"abc", b"ab"),
        ("text", {"raw_bytes": 3}, "text/plain", b"four", b"yes"),
        (
            "text",
            {"expanded_bytes": 2},
            "text/plain; charset=latin1",
            bytes([233, 233]),
            bytes([233]),
        ),
        ("text", {"segments": 1}, "text/plain", b"a\nb", b"a"),
        ("json", {"depth": 2}, "application/json", b"[[[0]]]", b'[["["]]'),
        ("json", {}, "application/json", b'{"a":1,"a":2}', b'{"a":1,"b":2}'),
        ("json", {}, "application/json", b"NaN", b"0"),
        ("jsonl", {}, "application/x-ndjson", b"1\n?", b"1\n2"),
        ("csv", {"delimiter": ";"}, "text/csv", b'"unterminated', b'a;"b;c"'),
        ("html", {"depth": 1}, "text/html", b"<i><b>yes</b></i>", b"<p>one<br/></p>"),
        ("html", {"segments": 1}, "text/html", b"<i>a</i>b", b"<i>a</i>"),
    ]
    for name, cfg, media, bad, ok in cases:
        parser = plugins[name].factory(cfg)
        with pytest.raises(InvalidValue):
            asyncio.run(parser.parse(CTX, record(media, bad)))
        assert asyncio.run(parser.parse(CTX, record(media, ok)))
    for media in (
        "text/plain; charset=unknown",
        "text/plain; charset=hex",
        "text/plain; other=x",
        "text/plain; charset=utf8; charset=ascii",
    ):
        with pytest.raises(InvalidValue):
            asyncio.run(plugins["text"].factory({}).parse(CTX, record(media, b"yes")))
    parser = plugins["text"].factory({})
    latin = record('text/plain; charset="iso-8859-1"', bytes([233]))
    with pytest.raises(InvalidValue, match="Foreign"):
        asyncio.run(parser.parse(context("other"), latin))
    assert asyncio.run(parser.parse(CTX, latin))[0].text == "é"


@hypothesis_example(b"\x00")
@given(st.binary(max_size=256))
def test_source_octets_are_lossless(raw):
    r = record("application/octet-stream", raw)
    assert r.content == base64.b64encode(raw).decode("ascii")
    assert SourceRecord.model_validate_json(r.model_dump_json()).raw_bytes(len(raw)) == raw


# Line breaks belong to the container formats. Exclude XML-forbidden scalars.
WORDS = st.text(alphabet="abc 09~=/:<>&'é\u2605", min_size=1, max_size=32)


@pytest.fixture(scope="module")
def registered_parsers():
    return parsers()


@hypothesis_example("0", "0")
@given(WORDS, WORDS)
def test_core_locators_round_trip_to_source_values(registered_parsers, left, right):
    csv_text = io.StringIO(newline="")
    csv.writer(csv_text).writerow([left, right])
    raws = {
        "text": left + "\r\n" + right,
        "markdown": "# " + left + "\n" + right,
        "csv": csv_text.getvalue(),
        "json": json.dumps({"/~": [left, right]}),
        "jsonl": "\n".join(json.dumps({"/~": v}) for v in (left, right)),
        "html": "<p>" + html.escape(left) + "</p>\n<p>" + html.escape(right) + "</p>",
    }
    for name, raw in raws.items():
        parts = asyncio.run(
            registered_parsers[name].factory({}).parse(CTX, record(CASES[name][0], raw.encode()))
        )
        restored = []
        for s in parts:
            loc = s.locator
            if name in ("text", "markdown"):
                expected = raw.splitlines()[int(loc.split(":")[1]) - 1]
            elif name == "csv":
                _, r, c = loc.split(":")
                expected = list(csv.reader(io.StringIO(raw, newline="")))[int(r) - 1][int(c) - 1]
            elif name == "html":
                _, start, end = loc.split(":")
                expected = html.unescape(raw[int(start) : int(end)])
            else:
                data = raw
                if name == "jsonl":
                    prefix, loc = loc.split("/", 1)
                    data = raw.splitlines()[int(prefix.split(":")[1]) - 1]
                expected = json.loads(data)
                for key in loc.removeprefix("json:").split("/")[1:]:
                    expected = (
                        expected[int(key)]
                        if isinstance(expected, list)
                        else expected[key.replace("~1", "/").replace("~0", "~")]
                    )
            assert s.text == expected and s.trust == "untrusted"
            restored.append(s.text)
        if name == "html":
            assert "".join(restored) == left + "\n" + right
        else:
            assert len(restored) == 2


@pytest.fixture(scope="module", params=["pdf", "docx", "pptx", "xlsx"])
def binary_format(request):
    """Load the optional library once, outside the deadline for each parse."""
    name = request.param
    available(name)
    import_module("pypdf" if name == "pdf" else "defusedxml.ElementTree")
    return name


@given(st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=20))
def test_binary_locators_round_trip(registered_parsers, binary_format, value):
    name = binary_format
    parser = registered_parsers[name].factory({})
    raw = pdf(value, compress=True) if name == "pdf" else office(name, value)
    segments = asyncio.run(parser.parse(CTX, record(CASES[name][0], raw)))
    assert all(cited_text(raw, segment.locator) == segment.text for segment in segments)
    assert (segments[0].locator, segments[0].text) == (CASES[name][2][0][0], value)


def test_source_record_preserves_the_legacy_wire_and_exposes_refused_observations(revisions):

    from eaief.kernel.refs import Ref
    from eaief.model import RecordRefusal

    identity = revisions("snp")
    snapshot = Ref("other_registered", identity["id"], 1, identity["tenant"])
    old = SourceRecord(
        locator="blank.txt", snapshot=snapshot, acl=(), media_type="text/plain", content=""
    )
    assert old.raw_bytes(0) == b"" and "refusal" not in json.loads(old.model_dump_json())
    failed = SourceRecord(
        locator="blank.txt",
        snapshot=snapshot,
        acl=(),
        media_type="text/plain",
        content="",
        refusal=RecordRefusal(reason="unreadable"),
    )
    restored = SourceRecord.model_validate_json(failed.model_dump_json())
    assert restored.refusal.reason == "unreadable" and restored.refusal.content_digest is None
    with pytest.raises(InvalidValue, match="unreadable"):
        restored.raw_bytes(0)


def test_optional_record_assertions_preserve_legacy_bytes_and_validate_declared_levels():
    from eaief.kernel.canonical import canonical_json
    from eaief.kernel.refs import Ref
    from tests.sources.examples import record

    original = record("text/plain", b"Ordinary notice.")
    wire = original.model_dump(mode="json")
    assert not {"tenant", "source", "classification"}.intersection(wire)
    assert SourceRecord.model_validate_json(canonical_json(wire)) == original
    target = Ref(
        "source", "src_" + original.snapshot.id.partition("_")[2], 1, original.snapshot.tenant
    )
    declared = SourceRecord(
        **(
            original.model_dump()
            | {
                "snapshot": original.snapshot,
                "source": target,
                "tenant": target.tenant,
                "classification": "restricted",
            }
        )
    )
    assert declared.raw_bytes(20) == original.raw_bytes(20)
    assert SourceRecord.model_validate_json(declared.model_dump_json()) == declared
    with pytest.raises(InvalidValue):
        SourceRecord.model_validate_json(canonical_json(wire | {"classification": "unregistered"}))
