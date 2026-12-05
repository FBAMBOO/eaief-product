"""Keep credential-shaped strings out of first-party fixture inputs, including compressed data."""

import gzip
import json
import re
import subprocess
from pathlib import Path

import pytest

pytestmark = [pytest.mark.security, pytest.mark.ac("WP08-A6"), pytest.mark.case("fixture-secrets")]
ROOT = Path(__file__).resolve().parents[2]
PROVIDERS = ROOT / "tests" / "providers" / "exchanges"
PATTERNS = (
    re.compile(rb"\bsk-(?:ant-|proj-|svcacct-)?[A-Za-z0-9_-]{20,}"),
    re.compile(rb"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{35,})"),
    re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----"),
)


def contains_credential(raw):
    return any(pattern.search(raw) for pattern in PATTERNS)


def test_all_first_party_fixtures_are_free_of_credential_shapes():
    # Embedded fixtures in test modules are included. Use Git's inventory to omit caches.
    filenames = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                "tests",
                "datasets",
            ],
            cwd=ROOT,
        )
        .decode()
        .split("\0")
    )
    flagged = []
    for filename in filter(None, filenames):
        path = ROOT / filename
        raw = path.read_bytes()
        if contains_credential(raw) or (
            path.suffix == ".gz" and contains_credential(gzip.decompress(raw))
        ):
            flagged.append(filename)
    assert not flagged, flagged


def test_fixture_scan_detects_constructed_canaries_without_disclosing_the_match():
    for prefix in (b"sk-", b"sk-ant-api03-", b"sk-proj-", b"ghp_", b"github_pat_"):
        assert contains_credential(prefix + b"A" * 48)
    assert contains_credential(b"-----BEGIN " + b"PRIVATE KEY-----")
    assert not contains_credential(b"secret://env/workshop-provider")
    assert not contains_credential(b"Bearer example")


def test_provider_exchange_fixtures_identify_their_source_and_version():
    exchanges = []
    for path in PROVIDERS.rglob("*.json"):
        fixture = json.loads(path.read_bytes())
        assert "request" in fixture, path
        exchanges.append(fixture["provenance"])
        assert fixture["api_version"] and fixture["reference"].startswith("https://"), path
        if fixture["provenance"] == "recorded":
            assert (
                fixture["recorded_date"] and fixture["scrubbed"] and fixture["response_sha256"]
            ), path
        else:
            assert fixture["provenance"] == "constructed" and "response" in fixture, path
    assert {"constructed", "recorded"} <= set(exchanges)
