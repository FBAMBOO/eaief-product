"""The default guard observes real resolver and connection calls without replacing socket objects."""

import json
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A1", "WP08-A2"),
    pytest.mark.case("suite-network-guard"),
]


def test_default_suite_refuses_attempts_even_if_caught_and_allows_loopback(pytester, request):
    source = Path(__file__).resolve().parents[1].joinpath("network_guard.py")
    pytester.makeconftest(source.read_text(encoding="utf-8"))
    pytester.makeini("[pytest]\nmarkers = live_model: optional model evaluation")
    pytester.makepyfile("""
import asyncio
import socket
import pytest

def test_name():
    try:
        socket.getaddrinfo("outside.invalid", 443)
    except PermissionError:
        return
    pytest.fail("Resolver was reached")

def test_address():
    with socket.socket() as client:
        with pytest.raises(PermissionError):
            client.connect(("192.0.2.1", 443))

def test_datagram():
    with socket.socket(type=socket.SOCK_DGRAM) as client:
        with pytest.raises(PermissionError):
            client.sendto(b"synthetic", ("192.0.2.1", 12345))

def test_async_connect():
    async def attempt():
        with socket.socket() as client:
            client.setblocking(False)
            with pytest.raises(PermissionError):
                await asyncio.get_running_loop().sock_connect(client, ("192.0.2.1", 443))
    asyncio.run(attempt())

def test_async_datagram():
    async def attempt():
        with socket.socket(type=socket.SOCK_DGRAM) as client:
            client.setblocking(False)
            with pytest.raises(PermissionError):
                await asyncio.get_running_loop().sock_sendto(client, b"synthetic", ("192.0.2.1", 12345))
    asyncio.run(attempt())

def test_supported_fixture():
    assert socket.getaddrinfo("localhost", 0)
    with socket.socket() as listener, socket.socket() as client:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        client.connect(listener.getsockname())
        with listener.accept()[0] as server:
            client.sendall(b"workshop")
            assert server.recv(8) == b"workshop"

@pytest.mark.live_model
def test_selected_live():
    assert True
""")
    raw = pytester.runpytest_subprocess("-q", "--tb=short")
    raw.assert_outcomes(failed=5, passed=1, deselected=1)
    assert "Default suite blocked off-host networking" in raw.stdout.str()
    # The opt-in control is entirely synthetic. Foundation refuses live selection even for it.
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("GITHUB_ACTIONS", raising=False)
        live = pytester.runpytest_subprocess("--live-model", "-q")
        live.assert_outcomes(passed=1, deselected=6)
        patch.setenv("GITHUB_ACTIONS", "true")
        disabled = pytester.runpytest_subprocess("--live-model", "-q")
        assert disabled.ret == pytest.ExitCode.USAGE_ERROR
    request.node.user_properties.extend(
        [
            (
                "raw",
                json.dumps(
                    {
                        "attempts": ["DNS", "TCP", "UDP", "async TCP", "async UDP"],
                        "loopback_echo": "workshop",
                    }
                ),
            ),
            (
                "delivered",
                json.dumps(
                    {"failed": 5, "passed": 1, "live_deselected": 1, "hosted_live_refused": True}
                ),
            ),
        ]
    )
