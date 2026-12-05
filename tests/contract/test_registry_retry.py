"""Run the dependency gate against deterministic public-release responses."""

import io
import json
import runpy
import ssl
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

pytestmark = pytest.mark.contract
GATE = Path(__file__).resolve().parents[2] / "tools/review_dependencies.py"
SHA = "a" * 64
DOC = {
    "info": {"license_expression": "MIT"},
    "urls": [{"filename": "sample.whl", "digests": {"sha256": SHA}}],
}


@pytest.fixture
def registry(tmp_path, monkeypatch):
    main = runpy.run_path(str(GATE))["main"]
    docs = tmp_path / "docs/development"
    docs.mkdir(parents=True)
    (docs / "licence-exceptions.toml").write_text("exception = []", encoding="utf-8")
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname="project"\nversion="1"\nsource={editable="."}\n'
        'dependencies=[{name="sample"}]\n[[package]]\nname="sample"\nversion="1"\n'
        'source={registry="https://pypi.org/simple"}\n'
        f'wheels=[{{url="https://files.pythonhosted.org/sample.whl", hash="sha256:{SHA}"}}]\n',
        encoding="utf-8",
    )
    inventory = docs / "third-party.md"

    def run(*outcomes):
        calls, pauses = [], []

        def open_metadata(url, timeout):
            assert url.endswith("/sample/1/json") and timeout == 30
            value = outcomes[len(calls)]
            calls.append(url)
            if isinstance(value, Exception):
                raise value
            return io.BytesIO(value if isinstance(value, bytes) else json.dumps(value).encode())

        monkeypatch.setitem(main.__globals__, "urlopen", open_metadata)
        monkeypatch.setitem(main.__globals__, "sleep", pauses.append)
        try:
            status = main(tmp_path)
        except (OSError, ValueError, KeyError) as exc:
            return calls, pauses, type(exc).__name__, 1
        return calls, pauses, None, status

    return run, inventory


def test_registry_unreachable_and_recovered_inventory(registry, request):
    run, inventory = registry
    error = URLError(TimeoutError("The handshake operation timed out"))
    calls, pauses, failure, status = run(error, error, error)
    assert (len(calls), failure, status, inventory.exists()) == (3, "URLError", 1, False)
    assert len(pauses) == 2 and all(0 < pause <= 1 for pause in pauses)
    calls, pauses, failure, status = run(error, DOC)
    assert (len(calls), len(pauses), failure, status) == (2, 1, None, 0)
    recovered = inventory.read_bytes()
    calls, pauses, failure, status = run(DOC)
    assert (len(calls), pauses, failure, status) == (1, [], None, 0)
    assert recovered == inventory.read_bytes()
    request.node.user_properties.extend(
        [
            (
                "raw",
                json.dumps(
                    {"unreachable_attempts": 3, "recovered_attempts": 2, "healthy_attempts": 1}
                ),
            ),
            (
                "delivered",
                json.dumps(
                    {
                        "unreachable_exit": 1,
                        "unreachable_inventory": False,
                        "recovered_matches_healthy": True,
                    }
                ),
            ),
        ]
    )


@pytest.mark.parametrize(
    "problem",
    [
        HTTPError("https://example.invalid", 503, "unavailable", {}, None),
        ssl.SSLCertVerificationError("invalid certificate"),
        URLError(ssl.SSLCertVerificationError("invalid certificate")),
        b"malformed JSON",
        {},
        {"info": {}, "urls": DOC["urls"]},
        DOC | {"urls": [{"filename": "sample.whl", "digests": {"sha256": "b" * 64}}]},
    ],
)
def test_registry_permanent_failure_is_never_retried(registry, problem):
    run, _ = registry
    calls, pauses, _, status = run(problem)
    assert (len(calls), pauses, status) == (1, [], 1)
