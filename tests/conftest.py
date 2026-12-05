"""Small synthetic wire fixtures shared by the domain and adapter suites."""

import subprocess
import sys
from datetime import UTC, datetime

import pytest

from eaief.kernel.clock import ControllableClock
from eaief.kernel.ids import IdGenerator

pytest_plugins = [
    "pytester",
    "tests.network_guard",
    "tests.stall_diagnostics",
    "tests.storage.fixtures",
    "tests.policy.examples",
]


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    """Reject incomplete acceptance metadata, including marks inherited from a module."""
    missing = []
    for item in items:
        if item.get_closest_marker("postgres"):
            item.user_properties.append(("storage_backend", "postgres"))
        ac = item.get_closest_marker("ac")
        case = item.get_closest_marker("case")
        if (ac is None) != (case is None):
            missing.append(f"{item.nodeid}: missing {'ac' if ac is None else 'case'} marker")
    if missing:
        raise pytest.UsageError("\n".join(missing))


@pytest.fixture
async def prepared_litellm(request, monkeypatch):
    """The optional hosted cell prepares its offline SDK at application startup."""
    if request.node.callspec.params.get("name") != "litellm":
        yield None
        return
    import anyio

    from eaief.adapters.models.litellm import prepare_litellm
    from tests.security.test_provider_transport import Keys

    canary = Keys().value.get_secret_value()
    monkeypatch.setenv("WORKSHOP_TEST_CREDENTIAL", canary)
    directories = []
    launch = anyio.open_process

    async def observed(command, **options):
        directories.append(options["cwd"])
        assert all(canary not in value for value in options["env"].values())
        return await launch(command, **options)

    monkeypatch.setattr(anyio, "open_process", observed)
    async with prepare_litellm(35) as converter:
        yield converter
        for directory in directories:
            for path in directory.rglob("*"):
                if path.is_file() and canary.encode() in path.read_bytes():
                    raise AssertionError("A local SDK file contained the credential.")
    assert all(not path.exists() for path in directories)


@pytest.fixture
def revisions():
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    ids = IdGenerator(clock)

    def revision(prefix):
        return dict(
            id=ids.new(prefix),
            tenant="workshop",
            revision=1,
            created_at=clock.now().isoformat(),
            created_by="curator",
        )

    return revision


def pytest_sessionfinish(session, exitstatus):
    """Check the model floor once, after the controller has combined all worker data."""
    if (
        exitstatus
        or hasattr(session.config, "workerinput")
        or session.config.getoption("no_cov")
        or not session.config.getoption("cov_source")
    ):
        return
    threshold = session.config.getoption("cov_fail_under")
    if threshold is None:
        return
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "coverage",
            "report",
            "--include=*/eaief/model/*",
            f"--fail-under={threshold}",
        ],
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    reporter = session.config.pluginmanager.getplugin("terminalreporter")
    if reporter is not None:
        reporter.write_line("Domain model coverage")
        reporter.write_line((result.stdout + result.stderr).strip())
    if result.returncode:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
