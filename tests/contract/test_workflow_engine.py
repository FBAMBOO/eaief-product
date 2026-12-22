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
from tests.workflow.examples import OPTIONS, engine, intake, pipeline, rows, setup, stranger

pytestmark = [pytest.mark.contract]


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


@pytest.mark.ac("WP13-A3", "WP13-A10")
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
            await stranger(world, ctx),
        ),
    )
    assert await world.chain() > 0


@pytest.mark.ac("WP13-A1", "WP13-A3")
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


@pytest.mark.ac("WP13-A2", "WP13-A6")
@pytest.mark.case("registry-and-mode-table")
def test_registry_matches_declared_stage_sequence_and_minimum_control_table():
    from itertools import combinations

    from eaief.engine.runtime import ANALYSIS
    from eaief.engine.stages import BRANCHES, EDGES, STAGES, select_mode
    from eaief.engine.stages import pipeline as configured
    from eaief.kernel.context import ControlMode
    from eaief.model.events import EVENTS

    assert tuple(STAGES) == tuple(f"RUN-{number:02}" for number in range(1, 22))
    for stage in STAGES.values():
        assert stage.inputs and stage.outputs and stage.operations and stage.states
        assert stage.span == f"eaief.stage.{stage.name}"
        assert set(stage.notices) <= EVENTS.keys()
        assert not stage.external or stage.budgets
        # 211.4.6: branch keys come from the closed set; a branch type is not also "always".
        assert all(key in BRANCHES and kind in EVENTS for key, kind in stage.branches)
        assert not {kind for _, kind in stage.branches} & set(stage.notices)
        assert set(stage.edges) <= set(EDGES)
        if stage.within is None:
            assert stage.notices[0] == "eaief.policy.decided.v1"
            assert ("denied", "eaief.audit.denied.v1") in stage.branches
        else:
            # A round-internal row names a pipeline row and declares nothing of its own.
            assert stage.within in ANALYSIS and STAGES[stage.within].within is None
            assert not (stage.notices or stage.branches or stage.edges)
    assert {s.name for s in STAGES.values() if s.within} == {"RUN-06", "RUN-07", "RUN-09", "RUN-10"}
    assert {s.name for s in STAGES.values() if "approval" in s.edges} == {"RUN-16"}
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


@pytest.mark.ac("WP13-A4")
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


@pytest.mark.ac("WP13-A1")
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


@pytest.mark.ac("WP13-A10")
@pytest.mark.case("temporal-worker-contract")
@pytest.mark.anyio
async def test_temporal_client_requires_confirmation_of_the_same_run(monkeypatch):
    import sys
    from dataclasses import replace
    from unittest.mock import AsyncMock, Mock

    from eaief.kernel.clock import SystemClock
    from eaief.kernel.context import ControlMode, RequestContext
    from eaief.kernel.errors import MissingRecord, StorageConflict
    from eaief.kernel.ids import IdGenerator
    from eaief.kernel.refs import Ref
    from eaief.model import JsonObject, Lease, Operation, Task, TaskState, WorkflowSignal

    monkeypatch.setitem(sys.modules, "temporalio.common", None)
    entry = discover_plugins("eaief.workflow")["temporal"]
    assert not {"leases", "checkpoints", "timers"} & set(entry.manifest.capabilities)
    options = entry.factory({"workflow": "Workshop", "task_queue": "Samples"})
    client = Mock()
    handle = client.get_workflow_handle.return_value
    client.start_workflow = AsyncMock(return_value=handle)
    authorize = AsyncMock()
    with pytest.raises(ConfigurationError, match="temporal extra"):
        options.bind_client(client, authorize)
    monkeypatch.setitem(
        sys.modules,
        "temporalio.common",
        SimpleNamespace(
            WorkflowIDReusePolicy=SimpleNamespace(REJECT_DUPLICATE="reject"),
            WorkflowIDConflictPolicy=SimpleNamespace(USE_EXISTING="existing"),
        ),
    )
    adapter = options.bind_client(client, authorize)
    clock = SystemClock()
    ids = IdGenerator(clock)
    tenant = ids.new("ten")
    ctx = RequestContext(
        tenant,
        ids.new("pri"),
        frozenset(),
        {},
        "Count",
        ids.new("req"),
        ids.new("trc"),
        ControlMode.AGENT_AUTONOMOUS,
    )
    metadata = dict(tenant=tenant, created_at=clock.now(), created_by=ctx.principal, revision=1)
    task = Task(
        **metadata,
        id=ids.new("tsk"),
        state=TaskState.RECEIVED,
        request=Ref("other_registered", ids.new("req"), 1, tenant),
        specification=Ref("specification", ids.new("spc"), 1, tenant),
    )
    run = Ref("other_registered", "wfr_" + task.id[4:], 1, tenant)
    op = Operation(
        **metadata,
        id=ids.new("opr"),
        command=Ref("other_registered", ids.new("cmd"), 1, tenant),
        status="running",
        run=run,
        task=Ref("task", task.id, 1, tenant),
    )

    def reply(name, command, **kwargs):
        return {"fingerprint": command["fingerprint"], "operation": op.model_dump(mode="json")}

    handle.query = AsyncMock(side_effect=reply)
    handle.execute_update = AsyncMock(side_effect=reply)
    assert await adapter.start(ctx, task, "start") == op
    assert await adapter.start(ctx, task, "start") == op
    first, second = client.start_workflow.await_args_list
    assert first == second and first.kwargs["id_reuse_policy"] == "reject"
    assert first.kwargs["id_conflict_policy"] == "existing"
    assert await adapter.query(ctx, run) == op
    client.get_workflow_handle.assert_called_with(first.kwargs["id"])
    signal = WorkflowSignal(
        name="answer", idempotency_key="sample", arguments=JsonObject({"count": 1})
    )
    await adapter.signal(ctx, run, signal)
    await adapter.signal(ctx, run, signal)
    assert handle.execute_update.await_args_list[0] == handle.execute_update.await_args_list[1]
    lease = Lease(
        resource=run, holder=ctx.principal, fence=2, expires_at=clock.now() + timedelta(seconds=30)
    )
    assert await adapter.resume(ctx, run, lease) == op
    assert handle.execute_update.await_args.args[1]["payload"]["fence"] == 2
    assert await adapter.cancel(ctx, run, "Stop the sample") == op
    assert [x.args[0] for x in handle.execute_update.await_args_list] == [
        "eaief.signal",
        "eaief.signal",
        "eaief.resume",
        "eaief.cancel",
    ]
    with pytest.raises(MissingRecord):
        await adapter.query(replace(ctx, tenant=ids.new("ten")), run)
    with pytest.raises(ConfigurationError):
        await adapter.query(replace(ctx, control_mode=ControlMode.HYBRID), run)
    assert authorize.await_count == 7
    handle.query.side_effect = None
    handle.query.return_value = {"fingerprint": "other", "operation": op.model_dump(mode="json")}
    with pytest.raises(StorageConflict):
        await adapter.query(ctx, run)
    handle.query.side_effect = RuntimeError("Private sample")
    with pytest.raises(StorageConflict) as exc:
        await adapter.query(ctx, run)
    assert exc.value.__context__ is None and "Private sample" not in str(exc.value)


@pytest.mark.ac("WP13-A10")
@pytest.mark.case("temporal-run-principal")
@pytest.mark.anyio
async def test_temporal_client_addresses_only_the_callers_own_workflow(monkeypatch):
    """M-1 (210.4) for Temporal: the workflow address binds tenant, principal and run."""
    import sys
    from dataclasses import replace
    from unittest.mock import AsyncMock, Mock

    from eaief.kernel.clock import SystemClock
    from eaief.kernel.context import ControlMode, RequestContext
    from eaief.kernel.errors import StorageConflict
    from eaief.kernel.ids import IdGenerator
    from eaief.kernel.refs import Ref
    from eaief.model import JsonObject, Operation, Task, TaskState, WorkflowSignal

    monkeypatch.setitem(
        sys.modules,
        "temporalio.common",
        SimpleNamespace(
            WorkflowIDReusePolicy=SimpleNamespace(REJECT_DUPLICATE="reject"),
            WorkflowIDConflictPolicy=SimpleNamespace(USE_EXISTING="existing"),
        ),
    )
    clock = SystemClock()
    ids = IdGenerator(clock)
    tenant = ids.new("ten")
    ctx = RequestContext(
        tenant,
        ids.new("pri"),
        frozenset(),
        {},
        "Count",
        ids.new("req"),
        ids.new("trc"),
        ControlMode.AGENT_AUTONOMOUS,
    )
    other = replace(ctx, principal=ids.new("pri"), request_id=ids.new("req"))
    metadata = dict(tenant=tenant, created_at=clock.now(), created_by=ctx.principal, revision=1)
    task = Task(
        **metadata,
        id=ids.new("tsk"),
        state=TaskState.RECEIVED,
        request=Ref("other_registered", ids.new("req"), 1, tenant),
        specification=Ref("specification", ids.new("spc"), 1, tenant),
    )
    run = Ref("other_registered", "wfr_" + task.id[4:], 1, tenant)
    op = Operation(
        **metadata,
        id=ids.new("opr"),
        command=Ref("other_registered", ids.new("cmd"), 1, tenant),
        status="running",
        run=run,
        task=Ref("task", task.id, 1, tenant),
    )

    def reply(name, command, **kwargs):
        return {"fingerprint": command["fingerprint"], "operation": op.model_dump(mode="json")}

    started = {}

    def handle_for(workflow_id):
        if workflow_id in started:
            return started[workflow_id]
        # A workflow that was never started answers nothing, as a real server reports it missing.
        unknown = Mock()
        unknown.query = AsyncMock(side_effect=RuntimeError("Workflow not found"))
        unknown.execute_update = AsyncMock(side_effect=RuntimeError("Workflow not found"))
        return unknown

    async def start_workflow(workflow, command, *, id, **kwargs):
        handle = started.setdefault(id, Mock())
        handle.query = AsyncMock(side_effect=reply)
        handle.execute_update = AsyncMock(side_effect=reply)
        return handle

    client = Mock()
    client.get_workflow_handle = Mock(side_effect=handle_for)
    client.start_workflow = start_workflow
    adapter = (
        discover_plugins("eaief.workflow")["temporal"]
        .factory({"workflow": "Workshop", "task_queue": "Samples"})
        .bind_client(client, AsyncMock())
    )
    assert await adapter.start(ctx, task, "start") == op
    (owned,) = started.values()
    wake = WorkflowSignal(name="answer", idempotency_key="wake", arguments=JsonObject({}))
    raw = {}
    for name, call in (
        ("query", lambda: adapter.query(other, run)),
        ("signal", lambda: adapter.signal(other, run, wake)),
        ("cancel", lambda: adapter.cancel(other, run, "Stop another requester's task")),
    ):
        try:
            raw[name] = {"returned": str(await call())}
        except Exception as exc:
            raw[name] = {"raised": type(exc).__name__}
    reached = owned.query.await_count - 1 + owned.execute_update.await_count
    print("RAW-M1-TEMPORAL", raw, "owner-workflow-calls", reached)
    assert raw == {name: {"raised": "StorageConflict"} for name in ("query", "signal", "cancel")}
    assert reached == 0
    # The owner's own calls are the positive control.
    assert await adapter.query(ctx, run) == op
    await adapter.signal(ctx, run, wake)
    assert await adapter.cancel(ctx, run, "Stop my task") == op
    assert [c.args[0] for c in owned.execute_update.await_args_list] == [
        "eaief.signal",
        "eaief.cancel",
    ]
    with pytest.raises(StorageConflict):
        await adapter.cancel(other, run, "Stop another requester's task")


@pytest.mark.ac("WP13-A2")
@pytest.mark.case("pipeline-independent-driver")
def test_stage_names_belong_to_the_configured_pipeline():
    import ast
    import re

    package = Path(__file__).resolve().parents[2] / "src/eaief"
    literals = {
        (file.relative_to(package).as_posix(), node.lineno)
        for directory in ("adapters/workflow", "ports")
        for file in (package / directory).rglob("*.py")
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.search(r"\bRUN-\d+\b", node.value)
    }
    assert not literals
