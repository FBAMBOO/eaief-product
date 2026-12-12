"""Run the same public kit through two independently discovered workflow entry points."""

from datetime import timedelta
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

import pytest

from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import discover_plugins
from eaief.model import SignalReceipt, WorkflowTimer
from eaief.ports.testing.workflow import Example, check_behaviour
from tests.workflow.examples import OPTIONS, engine, intake, pipeline, rows, setup

pytestmark = [pytest.mark.contract, pytest.mark.ac("WP13-A10")]


def install(tmp_path, monkeypatch):
    """Install a forwarding distribution outside the checkout, with real entry-point metadata."""
    source = tmp_path / "workshop_flow.py"
    copyfile(Path(__file__).parents[1] / "workflow/sample.py", source)
    info = tmp_path / "workshop_flow-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        "Metadata-Version: 2.2\nName: workshop-flow\nVersion: 1.0\n", encoding="utf-8"
    )
    (info / "entry_points.txt").write_text(
        "[eaief.workflow]\nsample = workshop_flow:sample\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))


@pytest.mark.case("installed-workflow-kit")
@pytest.mark.parametrize("name", ["local", "sample"])
@pytest.mark.anyio
async def test_public_workflow_kit(world, tmp_path, monkeypatch, name):
    if name == "sample":
        install(tmp_path, monkeypatch)
    service, ctx = await setup(world)
    calls = []
    stages = pipeline(calls)

    def restart():
        return engine(world, service, stages, name=name)

    async def timer(run):
        (one,) = [r for r in await rows(world, WorkflowTimer) if r.run == run]
        return one

    async def receipts(run):
        return sum(r.run == run for r in await rows(world, SignalReceipt))

    adapter = restart()
    if name == "sample":
        assert type(adapter).__module__ == "workshop_flow"
    await check_behaviour(
        adapter,
        Example(
            ctx,
            await intake(world, ctx),
            await intake(world, ctx),
            "continue",
            adapter.acquire,
            restart,
            lambda: world.database.clock.advance(timedelta(seconds=61)),
            lambda: tuple(name for name, _ in calls),
            ("scope", "assess", "finish"),
            timer,
            receipts,
        ),
    )
    assert await world.chain() > 0


@pytest.mark.case("closed-workflow-configuration")
def test_config_cannot_load_a_barrier_or_an_incapable_store():
    plugin = discover_plugins("eaief.workflow")["local"]
    assert "barrier" not in plugin.manifest.configuration_schema["properties"]
    with pytest.raises(ConfigurationError):
        plugin.factory({})
    for invalid in ({"barrier": "stop"}, {"renew_seconds": 60}, {"lease_seconds": 0}):
        with pytest.raises(ConfigurationError):
            plugin.factory(OPTIONS | invalid)
    with pytest.raises(ConfigurationError, match="indexed work"):
        plugin.factory(OPTIONS).bind(SimpleNamespace(store=object()), pipeline([]))
