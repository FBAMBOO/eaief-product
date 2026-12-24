"""Small synthetic wire fixtures shared by the domain and adapter suites."""

import os
import subprocess
import sys
from datetime import UTC, datetime

import pytest

from eaief.kernel.clock import ControllableClock
from eaief.kernel.ids import IdGenerator

pytest_plugins = [
    "pytester",
    "tests.network_guard",
    "tests.oracles.s1_report",
    "tests.runner_pressure",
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


@pytest.fixture(scope="module")
async def native_litellm_application(anyio_backend):
    """Prepare one application worker for this optional module's calls."""
    from contextlib import AsyncExitStack

    import anyio

    from eaief.adapters.models.litellm import prepare_litellm
    from tests.security.test_provider_transport import Keys

    canary = Keys().value.get_secret_value()
    directories = []
    launch = anyio.open_process

    async def observed(command, **options):
        directories.append(options["cwd"])
        if any(canary in value for value in options["env"].values()):
            raise AssertionError("A local SDK process inherited the credential.")
        return await launch(command, **options)

    async with AsyncExitStack() as stack:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("WORKSHOP_TEST_CREDENTIAL", canary)
            patch.setattr(anyio, "open_process", observed)
            converter = await stack.enter_async_context(prepare_litellm(35))
        yield converter, directories, canary
    assert converter.process.returncode is not None and all(
        not path.exists() for path in directories
    )


@pytest.fixture
def prepared_litellm(request):
    if request.node.callspec.params.get("name") != "litellm":
        yield None
        return
    assert os.environ.get("EAIEF_TEST_REQUIRE_LITELLM") == "1"
    converter, directories, canary = request.getfixturevalue("native_litellm_application")
    yield converter
    for directory in directories:
        for path in directory.rglob("*"):
            if path.is_file() and canary.encode() in path.read_bytes():
                raise AssertionError("A local SDK file contained the credential.")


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
