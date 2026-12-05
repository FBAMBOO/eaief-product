"""Refuse off-host networking during default pytest collection, setup, tests and teardown."""

import ipaddress
import os
import sys
from collections import deque

import pytest


def _loopback(host):
    if host is None or host in ("127.0.0.1", "::1", "localhost", b"localhost"):
        return True
    if isinstance(host, bytes):
        try:
            host = host.decode("ascii")
        except UnicodeDecodeError:
            return False
    if isinstance(host, str) and host.lower().removesuffix(".") == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or (mapped is not None and mapped.is_loopback)


class NetworkGuard:
    def __init__(self):
        self.active = True
        self.events = deque()

    def check(self, event, host):
        if self.active and not _loopback(host):
            self.events.append(event)
            raise PermissionError(f"Default suite blocked off-host networking ({event}).")

    def audit(self, event, args):
        if not self.active:
            return
        if event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}:
            self.check(event, args[0])
        elif event == "socket.getnameinfo":
            self.check(event, args[0][0])
        elif event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
            address = args[1]
            if isinstance(address, tuple):
                self.check(event, address[0])

    def drain(self):
        events = []
        while self.events:
            events.append(self.events.popleft())
        return ", ".join(sorted(set(events)))


def pytest_addoption(parser):
    parser.addoption(
        "--live-model",
        action="store_true",
        help="Select explicitly marked live model evaluations outside CI.",
    )


def pytest_configure(config):
    live = config.getoption("--live-model")
    if live and os.environ.get("GITHUB_ACTIONS") == "true":
        raise pytest.UsageError("Foundation CI excludes live model evaluations.")
    guard = NetworkGuard()
    config._eaief_network_guard = guard
    sys.addaudithook(guard.audit)
    if sys.platform == "win32":
        # IOCP ConnectEx/WSASendTo do not emit the socketmodule audit events. Guard the
        # application submission points. The proactor self-pipe uses socketpair + recv.
        from asyncio.windows_events import IocpProactor

        patch = pytest.MonkeyPatch()
        config.add_cleanup(patch.undo)

        connect = IocpProactor.connect
        sendto = IocpProactor.sendto

        def checked_connect(proactor, conn, address):
            if isinstance(address, tuple):
                guard.check("proactor.connect", address[0])
            return connect(proactor, conn, address)

        def checked_sendto(proactor, conn, buf, flags=0, addr=None):
            if isinstance(addr, tuple):
                guard.check("proactor.sendto", addr[0])
            return sendto(proactor, conn, buf, flags, addr)

        patch.setattr(IocpProactor, "connect", checked_connect)
        patch.setattr(IocpProactor, "sendto", checked_sendto)


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    live = config.getoption("--live-model")
    deselected = [item for item in items if bool(item.get_closest_marker("live_model")) != live]
    if deselected:
        selected = set(deselected)
        items[:] = [item for item in items if item not in selected]
        config.hook.pytest_deselected(items=deselected)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item):
    guard = item.config._eaief_network_guard
    guard.active = not (
        item.config.getoption("--live-model") and item.get_closest_marker("live_model")
    )
    try:
        yield
    finally:
        guard.active = True


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item):
    outcome = yield
    events = item.config._eaief_network_guard.drain()
    if events:
        report = outcome.get_result()
        message = f"Default suite blocked off-host networking ({events})."
        if report.failed:
            report.sections.append(("Network guard", message))
        else:
            report.outcome = "failed"
            report.longrepr = message


def pytest_sessionfinish(session):
    events = session.config._eaief_network_guard.drain()
    if events:
        reporter = session.config.pluginmanager.getplugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(f"Default suite blocked off-host networking ({events}).")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_unconfigure(config):
    guard = getattr(config, "_eaief_network_guard", None)
    if guard:
        guard.active = False
