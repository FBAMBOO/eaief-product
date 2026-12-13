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


@pytest.mark.case("registry-and-mode-table")
def test_registry_matches_declared_stage_sequence_and_minimum_control_table():
    from itertools import combinations

    from eaief.engine.stages import STAGES, select_mode
    from eaief.engine.stages import pipeline as configured
    from eaief.kernel.context import ControlMode
    from eaief.model.events import EVENTS

    assert tuple(STAGES) == tuple(f"RUN-{number:02}" for number in range(1, 22))
    for stage in STAGES.values():
        assert stage.inputs and stage.outputs and stage.operations and stage.states
        assert stage.span == f"eaief.stage.{stage.name}"
        assert set(stage.notices) <= EVENTS.keys()
        assert not stage.external or stage.budgets
    a, h, c = (ControlMode.AGENT_AUTONOMOUS, ControlMode.HYBRID, ControlMode.EAIEF_CONTROLLED)
    modes = (a, h, c)
    matrix = {
        a: ("---", "A--", "---", "---", "A--", "A--", "---", "A--"),
        h: ("---", "A--", "HH-", "---", "HH-", "A--", "HH-", "HH-"),
        c: ("---", "A--", "HH-", "CCC", "HH-", "CCC", "CCC", "CCC"),
    }
    by_letter = {"-": None, "A": a, "H": h, "C": c}
    columns = [subset for n in range(4) for subset in combinations(modes, n)]
    reasons = set()
    for request, row in matrix.items():
        for declared, cells in zip(columns, row, strict=True):
            for minimum, expected in zip(modes, cells, strict=True):
                selected = select_mode(request, minimum, (modes, declared))
                assert selected.declared == declared
                assert selected.effective == by_letter[expected]
                reasons.add(selected.reason)
    assert reasons == {"requested", "degraded", "unsupported", "below_minimum"}
    assert select_mode(c, c, (modes,), current=h).reason == "below_minimum"
    assert select_mode(h, a, ((a,), (h,))).reason == "unsupported"
    with pytest.raises(ConfigurationError):
        select_mode(c, a, ())
    all_names = tuple(STAGES)
    assert configured(all_names, h, model=True) == tuple(STAGES.values())
    for missing in ("RUN-11", "RUN-15", "RUN-19", "RUN-20"):
        with pytest.raises(ConfigurationError):
            configured(tuple(n for n in all_names if n != missing), h, model=True)
    for invalid in ((), ("RUN-22",), all_names[::-1], (*all_names, "RUN-01")):
        with pytest.raises(ConfigurationError):
            configured(invalid, c, model=True)
    with pytest.raises(ConfigurationError, match="model provider"):
        configured(all_names, c, model=False)


@pytest.mark.case("delivery-state-table")
def test_a_task_cannot_claim_more_than_the_delivery():
    from eaief.engine.stages import destination
    from eaief.kernel.context import ControlMode
    from eaief.kernel.errors import InvalidValue

    controlled = ControlMode.EAIEF_CONTROLLED
    for mode in ControlMode:
        for delivery in ("released", "qualified", "withheld", "escalated"):
            for decision, state in (
                ("blocked", "blocked"),
                ("not_evaluated", "blocked"),
                ("awaiting_input", "waiting_human"),
            ):
                stop = destination(decision, delivery, mode)
                assert (stop.state, stop.outcome) == (state, None)
                assert (stop.reason == "unassessed") == (decision == "not_evaluated")
            for decision in ("ready", "not_applicable", "conditional"):
                end = destination(decision, delivery, mode)
                if delivery == "escalated":
                    assert end.review and end.state == "validating" and end.outcome is None
                elif delivery != "released":
                    assert (end.state, end.outcome) == ("partial", delivery)
                elif decision == "conditional":
                    assert (end.state, end.outcome) == ("partial", "conditional")
                else:
                    assert (end.state, end.outcome) == ("completed", "released")
        if mode == ControlMode.AGENT_AUTONOMOUS:
            assert destination("ready", None, mode).outcome == "ungated"
        else:
            with pytest.raises(InvalidValue):
                destination("ready", None, mode)
    for verdict, label in (
        ("release", "released_by_review"),
        ("withhold", "withheld_by_review"),
        ("expired", "review_expired"),
    ):
        reviewed = destination("ready", "escalated", controlled, review=verdict)
        assert (reviewed.state, reviewed.outcome) == ("partial", label)
    with pytest.raises(InvalidValue):
        destination("ready", "withheld", controlled, review="release")
    with pytest.raises(InvalidValue):
        destination("unknown", "released", controlled)


@pytest.mark.case("embedded-store")
@pytest.mark.anyio
async def test_engine_open_requires_an_explicit_file_and_disposes_on_configuration_error(tmp_path):
    from eaief import Engine
    from eaief.kernel.config import Settings

    path = tmp_path / "workshop.db"
    attempts = []

    async def configure(policy):
        store = policy.store
        assert type(policy.engine()).__name__ == "BuiltinEngine"
        assert store.engine.url.get_backend_name() == "sqlite"
        assert Path(store.engine.url.database) == path
        async with store.engine.connect() as connection:
            assert (await connection.exec_driver_sql("select 1")).scalar_one() == 1
        attempts.append(store.engine.pool)
        raise ConfigurationError("The host has not installed a model.")

    with pytest.raises(ConfigurationError, match="explicit"):
        async with Engine.open(Settings(), "", configure):
            pytest.fail("The host must select a store.")
    assert not attempts and not path.exists()
    with pytest.raises(ConfigurationError, match="model"):
        async with Engine.open(Settings(), str(path), configure):
            pytest.fail("Configuration must finish before admission.")
    assert path.is_file() and len(attempts) == 1
    assert attempts[0].checkedout() == attempts[0].checkedin() == 0
