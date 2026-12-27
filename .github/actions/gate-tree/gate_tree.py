"""Pull-request storage checks for the two local xdist workers."""

import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path

import pytest

_BLOBS = {
    "tests/integration/test_storage_blob_durability.py",
    "tests/integration/test_storage_blob_publication.py",
    "tests/integration/test_storage_blob_provisioning.py",
    "tests/integration/test_storage_blobs.py",
}
_LINKS = {
    "tests/unit/test_tool_boundaries.py::test_sql_target_cannot_alias_store",
    "tests/security/test_source_boundaries.py::test_filesystem_only_returns_regular_confined_files",
    "tests/contract/test_secret_providers.py::test_file_provider_rejects_directory_invalid_utf8_and_escape",
}


def _disk_case(nodeid):
    module = nodeid.partition("::")[0]
    return (
        module in _BLOBS
        or module == "tests/security/test_source_hardlinks.py"
        or nodeid.partition("[")[0] in _LINKS
    )


def _filesystem(path):
    return subprocess.check_output(
        ["findmnt", "-n", "-o", "FSTYPE", "--target", path], text=True
    ).strip()


def _usage(root):
    stats = os.statvfs(root / "memory")
    used = (stats.f_blocks - stats.f_bfree) * stats.f_frsize
    return f"pytest tmpfs used={used} cap={stats.f_blocks * stats.f_frsize} bytes"


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    """Check before xdist starts collection, including workers with no tmp_path users."""
    config = session.config
    root = Path(os.environ["EAIEF_GATE_TREE"])
    mount = root / "memory"
    if not mount.is_mount() or _filesystem(mount) != "tmpfs":
        raise pytest.UsageError(f"Missing private pytest tmpfs mount at {mount}")
    worker = getattr(config, "workerinput", {}).get("workerid", "controller")
    # Check the configured path before pytest can remove an explicit --basetemp directory.
    given = config.option.basetemp
    if given and mount not in Path(given).resolve().parents:
        raise pytest.UsageError(f"{worker} pytest base {given} is outside {mount}")
    base = config._tmp_path_factory.getbasetemp()
    kind = _filesystem(base)
    if kind != "tmpfs" or mount not in base.parents or base.stat().st_dev != mount.stat().st_dev:
        raise pytest.UsageError(f"{worker} pytest base {base} ({kind}) is off the private tmpfs")
    if worker != "controller":
        # Nested pytest probes have their own configuration.
        os.environ.pop("PYTEST_PLUGINS", None)
        (root / worker).write_text(
            f"{worker} pytest base={base} filesystem={kind} SQLite={sqlite3.sqlite_version}",
            encoding="utf-8",
        )


def pytest_testnodeready(node):
    """The controller prints the worker's measurement outside capture."""
    root = Path(os.environ["EAIEF_GATE_TREE"])
    record = root / node.gateway.id
    if not record.is_file():
        raise pytest.UsageError(f"{node.gateway.id} did not verify its pytest tmpfs base")
    message = record.read_text(encoding="utf-8")
    node.config.pluginmanager.getplugin("terminalreporter").write_line(message)


def pytest_testnodedown(node, error):
    """A worker lost before collection can leave xdist with zero failures."""
    if error and not (Path(os.environ["EAIEF_GATE_TREE"]) / node.gateway.id).is_file():
        raise pytest.UsageError(f"{node.gateway.id} failed pytest tmpfs setup: {error}")


@pytest.fixture
def tmp_path(request, tmp_path):
    """Keep the ordinary fixture unchanged except for disk-sensitive cases."""
    if not _disk_case(request.node.nodeid):
        return tmp_path
    disk = Path(os.environ["EAIEF_GATE_TREE"]) / "disk"
    path = Path(tempfile.mkdtemp(dir=disk))
    kind = _filesystem(path)
    if kind in {"tmpfs", "ramfs"} or path.stat().st_dev == tmp_path.stat().st_dev:
        pytest.fail(f"Durability case requires a disk directory, got {path} ({kind})")
    request.node.user_properties.append(("durability_filesystem", kind))
    return path


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item):
    report = yield
    if report.failed:
        root = Path(os.environ["EAIEF_GATE_TREE"])
        usage = _usage(root)
        report.sections.append(("Test storage", usage))
        if report.when == "teardown":
            report.user_properties.append(("test_storage", usage))
        else:
            item.user_properties.append(("test_storage", usage))
        if any(s in report.longreprtext for s in ("No space left", "SQLITE_FULL", "disk is full")):
            (root / "full").touch()
    return report


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(_usage(Path(os.environ["EAIEF_GATE_TREE"])))
