"""Task runtime refusals: installation, entry points and the stage drivers (ruling 208.4)."""

from collections import Counter

import pytest

from tests.workflow.embedded import embedded_analysis

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


COHERENT = "Configure one coherent tenant and service pipeline."


@pytest.mark.ac("WP13-A1")
@pytest.mark.case("runtime-configuration")
async def test_runtime_refuses_an_incoherent_installation(world, tmp_path, monkeypatch):
    """185.7: each configuration disjunct of the installation and the task runtime refuses alone."""

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        import copy
        from dataclasses import replace

        from eaief.adapters.storage import SQLStore
        from eaief.kernel.config import Settings
        from eaief.kernel.context import ControlMode
        from eaief.kernel.errors import ConfigurationError
        from eaief.kernel.plugins import Plugin, discover_plugins
        from eaief.model import JsonObject
        from eaief.services import task_runtime
        from eaief.services.budget import BudgetedCalls, BudgetLedger
        from eaief.services.policy import Enforcement
        from eaief.services.policy.risk import RISK
        from eaief.services.task_actions import ActionSettings, Proposal
        from eaief.services.task_runtime import Tasks, installation
        from eaief.services.workflow import WorkflowAccess

        config = engine.config
        stages, final, spans = engine.tasks.stages, engine.tasks.final, engine.tasks.spans
        destinations = engine.context.destinations
        foreign = replace(config.adapter, tenant=w.service.ids.new("tnt"))
        planner = w.target("adapter", "adp")
        destinations[foreign] = destinations[config.adapter]
        destinations[planner] = replace(
            destinations[config.adapter], output_schema=JsonObject(Proposal.model_json_schema())
        )
        bare = w.target("adapter", "adp")
        destinations[bare] = replace(destinations[config.adapter], output_schema=None)
        broker = type("Broker", (), {"policy": w.service})()
        actions = ActionSettings(
            broker,
            planner,
            planner,
            "internal",
            "single",
            dict.fromkeys(RISK, ControlMode.EAIEF_CONTROLLED),
            "block",
            "replan",
            1,
        )

        async def agent(caller, task, package):
            raise AssertionError("The constructor must not call the agent.")

        store = SQLStore(w.database.store.engine, w.database.clock)
        elsewhere = WorkflowAccess(
            Enforcement(store, w.database.clock, w.service.engine),
            config.access.coordinators,
        )
        loop = copy.copy(config.enrichment)
        loop.gate = copy.copy(config.enrichment.gate)
        hybrid = Settings(control_mode=ControlMode.HYBRID)
        invalid = {
            "244.1": dict(settings=hybrid, actions=actions),
            "244.3": dict(close_seconds=10.0),
            "244.4": dict(close_seconds=0),
            "244.5": dict(label="  "),
            "244.6": dict(rounds=2.0),
            "244.7": dict(rounds=-1),
            "244.8": dict(bounds=()),
            "244.9": dict(model=None),
            "244.10": dict(adapter=w.target("adapter", "adp")),
            "244.11-absent": dict(actions=replace(actions, planner=w.target("adapter", "adp"))),
            "244.11-schema": dict(actions=replace(actions, planner=bare)),
            "244.12": dict(adapter=foreign),
            "244.13": dict(reviewer=replace(config.reviewer, tenant=foreign.tenant)),
            "244.14": dict(review_seconds=120.0),
            "244.15": dict(review_seconds=0),
            "244.16": dict(access=elsewhere),
            "244.17": dict(enrichment=loop),
            "244.18": dict(
                calls=BudgetedCalls(BudgetLedger(w.service), {"completion": frozenset({"calls"})})
            ),
            "249.1": dict(workflow="unregistered"),
            "249.2": dict(workflow="temporal"),
        }
        # Positive controls: the unaltered runtime and coherent action settings both bind.
        for valid in (
            config,
            replace(config, actions=actions),
            replace(config, settings=hybrid, actions=replace(actions, agent=agent)),
        ):
            assert Tasks(valid, stages, final, spans=spans).stages == stages
        for name, fields in invalid.items():
            message = "capability" if name.startswith("249") else COHERENT
            with pytest.raises(ConfigurationError, match=message):
                Tasks(replace(config, **fields), stages, final, spans=spans)
        # 252.1: an installed workflow whose factory cannot bind a stage driver.
        local = discover_plugins("eaief.workflow")["local"]
        unbound = {"local": Plugin(local.manifest, lambda options: object())}
        with monkeypatch.context() as patch:
            patch.setattr(task_runtime, "discover_plugins", lambda group: unbound)
            with pytest.raises(ConfigurationError, match="cannot bind a stage driver"):
                Tasks(config, stages, final, spans=spans)

        # The host installation: the selected store, policy and settings throughout.
        location = str(tmp_path / "installed.db")
        settings = config.settings

        def configure(**fields):
            async def build(policy):
                delivery = copy.copy(config.delivery)
                delivery.policy = policy
                return replace(config, **(dict(location=location, delivery=delivery) | fields))

            return build

        async with installation(settings, location, configure()) as installed:
            assert installed.location == location and installed.settings == settings
        for fields in (
            dict(location=str(tmp_path / "other.db")),
            dict(settings=hybrid),
            dict(delivery=config.delivery),
        ):
            with pytest.raises(ConfigurationError, match="selected store, policy and settings"):
                async with installation(settings, location, configure(**fields)):
                    pytest.fail("An incoherent installation must not be yielded.")
        with monkeypatch.context() as patch:
            patch.setattr(task_runtime, "discover_plugins", lambda group: {})
            with pytest.raises(ConfigurationError, match="built-in policy engine is unavailable"):
                async with installation(settings, location, configure()):
                    pytest.fail("No policy engine was installed.")
        # 210.6.4: zero or two storage entry points are a configuration error, not an unpacking one.
        from types import SimpleNamespace

        group = dict(group="eaief.storage", name="open")
        (opener,) = task_runtime.distribution("eaief").entry_points.select(**group)
        for found in ((), (opener, opener)):
            points = SimpleNamespace(select=lambda found=found, **_: found)
            installed = SimpleNamespace(entry_points=points)
            with monkeypatch.context() as patch:
                patch.setattr(task_runtime, "distribution", lambda name, i=installed: i)
                with pytest.raises(ConfigurationError, match="exactly one storage entry point"):
                    async with installation(settings, location, configure()):
                        pytest.fail("No single store was installed.")

    await embedded_analysis(world, "041-statement", tmp_path, interruption=check)


@pytest.mark.ac("WP13-A1", "WP13-A4")
@pytest.mark.case("runtime-entry-points")
async def test_runtime_entry_points_refuse_foreign_or_unbound_targets(world, tmp_path):
    """185.7: create, run, cancel, delivered, operation reads, serve and close each refuse."""

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        from dataclasses import asdict, replace

        import anyio

        from eaief import Engine
        from eaief.adapters.workflow.records import ref
        from eaief.kernel.errors import (
            ConfigurationError,
            InvalidValue,
            MissingRecord,
            OperationTimeout,
            PolicyDenied,
            StorageConflict,
        )
        from eaief.model import CancelTask, Operation, RunTask, Task, WorkflowRun
        from eaief.ports import transaction
        from eaief.ports.workflow_storage import workflow_data
        from tests.requirements.examples import meta, revise
        from tests.workflow.examples import rows

        tasks, operations = engine.tasks, engine.operations
        stranger = replace(ctx, tenant=w.service.ids.new("tnt"))
        # 650.1 and 648.1: another tenant, then a closed engine, create nothing.
        with pytest.raises(MissingRecord, match="Task configuration unavailable"):
            await tasks.create(stranger, create, prompt, envelope, t.s)
        closed = Engine(engine.config)
        await closed.close()
        with pytest.raises(ConfigurationError, match="The engine has closed"):
            await closed.tasks.create(ctx, create, prompt, envelope, t.s)
        assert not await rows(w, Task)
        op = await tasks.create(ctx, create, prompt, envelope, t.s)
        target = ref(op)
        assert await operations.read(ctx, target) == op
        # 772.1, 772.2 and 778: another kind, another tenant and an absent operation.
        absent = replace(target, id=w.service.ids.new("opr"))
        for other in (
            replace(target, kind="other_registered"),
            replace(target, tenant=stranger.tenant),
            absent,
        ):
            with pytest.raises(MissingRecord, match=r"^Operation unavailable\.$"):
                await operations.read(ctx, other)
        # 760.1: a task without a delivery has nothing to read.
        with pytest.raises(MissingRecord, match="Delivery unavailable"):
            await tasks.delivered(ctx, op.task)

        def command(kind, **fields):
            extra = dict(reason="Changed scope") if kind is CancelTask else {}
            return kind(
                **(meta(w, "cmd") | dict(task=op.task, idempotency_key=kind.__name__) | fields),
                **extra,
            )

        stopped = await tasks.cancel(ctx, command(CancelTask))
        assert stopped.status == "cancelled" and not sent
        assert await tasks.run(ctx, command(RunTask)) == stopped
        # 701.x and 747.x: a command authored by someone else or for another tenant.
        for fields in (dict(created_by=w.service.ids.new("pri")), dict(tenant=stranger.tenant)):
            for kind, call in ((RunTask, tasks.run), (CancelTask, tasks.cancel)):
                with pytest.raises(PolicyDenied, match="The action is not authorised"):
                    await call(ctx, command(kind, **fields))

        async def head(unit):
            data = await workflow_data(unit)
            return await (await unit.repository(WorkflowRun)).get(await data.head(op.run))

        async def point(operation):
            async with transaction(w.database.store, ctx) as unit:
                current = await head(unit)
                await (await unit.repository(Operation)).append(operation, operation.revision - 1)
                moved = revise(
                    current, revision=current.revision + 1, operation=asdict(ref(operation))
                )
                await (await unit.repository(WorkflowRun)).append(moved, moved.revision - 1)
                await (await workflow_data(unit)).track(moved, None)

        # 705.1, 750.1 and 780.1: the current operation names no workflow run. Since 208.5 the
        # task read refuses it first, so 705.1 and 750.1 are defence in depth behind that check.
        unbound = revise(stopped, revision=stopped.revision + 1, run=None)
        await point(unbound)
        for kind, call in ((RunTask, tasks.run), (CancelTask, tasks.cancel)):
            with pytest.raises(
                StorageConflict, match=r"^The task operation belongs to another run\.$"
            ):
                await call(ctx, command(kind, idempotency_key="unbound"))
        with pytest.raises(MissingRecord, match=r"^Operation unavailable\.$"):
            await operations.read(ctx, ref(unbound))
        # 785.2: the run now reports another operation; only that one is readable.
        successor = revise(stopped, id=w.service.ids.new("opr"), revision=1)
        await point(successor)
        assert await operations.read(ctx, ref(successor)) == successor
        with pytest.raises(MissingRecord, match=r"^Operation unavailable\.$"):
            await operations.read(ctx, ref(stopped))

        # 337.1: a tick failure is re-raised while the engine is open; close ends serve quietly.
        async def late(holder, *, sweep):
            raise OperationTimeout("Stage deadline expired.")

        failing = Engine(engine.config)
        failing.tasks.workflow.tick = late
        with pytest.raises(OperationTimeout, match="Stage deadline expired"):
            await failing.tasks.serve()
        serving = Engine(engine.config)
        with anyio.fail_after(15):
            async with anyio.create_task_group() as group:
                group.start_soon(serving.tasks.serve)
                await anyio.sleep(0.5)
                await serving.close()
        # 315: a worker that outlives close_seconds; an idle engine closes at once.
        stuck = Engine(replace(engine.config, close_seconds=1))
        entered = anyio.Event()

        async def worker():
            async with stuck.tasks._work():
                entered.set()
                with anyio.CancelScope(shield=True):
                    await anyio.sleep(1.5)

        async with anyio.create_task_group() as group:
            group.start_soon(worker)
            await entered.wait()
            with pytest.raises(OperationTimeout, match="Worker shutdown exceeded"):
                await stuck.close()
        await Engine(engine.config).close()
        # 165: a bound stage never runs without its service preparation.
        for stage in tasks.workflow.stages:
            with pytest.raises(InvalidValue, match="requires service preparation"):
                await stage.apply(None)

    await embedded_analysis(world, "041-statement", tmp_path, interruption=check)


class _Driver:
    """Advance one run stage by stage and build fresh stage invocations at its cursor."""

    def __init__(self, w, ctx, tasks, run):
        self.w, self.ctx, self.tasks, self.run = w, ctx, tasks, run
        self.lease = None

    async def at(self, tasks=None):
        from eaief.kernel.canonical import digest
        from eaief.ports.workflow import Invocation

        tasks = tasks or self.tasks
        if self.lease is None:
            self.lease = await tasks.workflow.acquire(self.run, self.w.service.ids.new("req"))
        pos, epoch = await tasks.workflow._admit(self.ctx, self.run, self.lease)
        stage = tasks.workflow.stages[pos.run.cursor]
        iteration = stage.iteration + pos.task.specification.revision - 1 + epoch
        key = digest(["probe", self.w.service.ids.new("req"), iteration])
        caller = await tasks.access.requester(self.run, self.lease, pos.run, key)
        return stage.name, Invocation(caller, pos.task, pos.run, self.lease, iteration)

    async def until(self, name):
        while (await self.at())[0] != name:
            op, suspended = await self.tasks.workflow.advance(self.ctx, self.run, self.lease)
            self.lease = None
            assert op.status == "running" and not suspended, op

    async def drive(self, name, tasks=None):
        _, item = await self.at(tasks)
        # The bound stage wrapper: the driver's preparation plus its span.
        return await (tasks or self.tasks)._prepare(name)(item), item


class _Model:
    """The configured provider, optionally altering the terminal chunk it returns."""

    def __init__(self, inner):
        self.inner, self.change = inner, None

    async def complete_context(self, *args, **kwargs):
        chunk = await self.inner.complete_context(*args, **kwargs)
        return chunk if self.change is None else self.change(chunk)


async def _publication(w, ctx, config, tasks, op, driver, monkeypatch):
    """RUN-03: the publication refuses another run generation or fence (447.x), 479.1, 372.2."""
    from dataclasses import replace

    from eaief import Engine
    from eaief.kernel.context import ControlMode
    from eaief.kernel.errors import InvalidValue, PolicyDenied, StorageConflict
    from eaief.kernel.refs import Ref
    from eaief.model import AdapterManifest
    from eaief.ports import transaction
    from eaief.ports.workflow import Step
    from tests.requirements.examples import meta, revise

    publish, item = await driver.drive("RUN-03")
    async with transaction(w.database.store, ctx, write=False) as unit:
        step = Step(unit, item.context, item.task, item.run, item.lease.fence)
        assert (await publish(step)).state == "scoped"
        later = revise(item.run, revision=item.run.revision + 1)
        for changed in (replace(step, run=later), replace(step, fence=step.fence + 1)):
            with pytest.raises(StorageConflict, match="Mismatched stage generation"):
                await publish(changed)
    # 479.1: an intake stage has no stored gate assessment to drive.
    with pytest.raises(InvalidValue, match="no stored gate assessment"):
        await driver.drive("RUN-02")
    # 372.2: a reinstalled manifest that can only honor a lower mode than the active one.
    lower = AdapterManifest(
        **meta(w, "adp"),
        name="local",
        version="1",
        port="WorkflowEngine",
        capabilities=("checkpoints",),
        control_modes=(ControlMode.HYBRID,),
        observable_fields=(),
        limitations=(),
    )
    async with transaction(w.database.store, ctx) as unit:
        await (await unit.repository(AdapterManifest)).append(lower, 0)
    assert item.task.effective_mode == ControlMode.EAIEF_CONTROLLED
    reinstalled = Engine(
        replace(
            config,
            manifest=Ref("adapter", lower.id, 1, ctx.tenant),
            minimum=ControlMode.HYBRID,
        )
    ).tasks
    with pytest.raises(PolicyDenied, match="can no longer honor the active control mode"):
        await driver.drive("RUN-03", reinstalled)
    # Control: the configured installation still publishes the same stage.
    publish, item = await driver.drive("RUN-03")
    async with transaction(w.database.store, ctx, write=False) as unit:
        step = Step(unit, item.context, item.task, item.run, item.lease.fence)
        assert (await publish(step)).state == "scoped"


async def _gate(w, ctx, config, tasks, op, driver, monkeypatch):
    """RUN-11: the stored report must still be the current published gate (419.x), 576.1."""
    from dataclasses import asdict, replace

    from eaief import Engine
    from eaief.kernel.canonical import canonical_json
    from eaief.kernel.errors import StorageConflict
    from eaief.model import GatePublication, JsonObject, SufficiencyReport
    from eaief.model.context_address import gate_key
    from eaief.ports import transaction
    from eaief.services.task_runtime import _result
    from tests.requirements.examples import revise
    from tests.workflow.examples import rows

    await driver.until("RUN-11")
    _, item = await driver.at()
    await tasks._drive("RUN-11", item)
    unpublished = Engine(replace(config, label="Unpublished stage")).tasks
    async with transaction(w.database.store, ctx, write=False) as unit:
        stored = (await _result(unit, item.run, "RUN-08", item.iteration)).outputs[-1][0]
        raw = await (await unit.security()).get("gate-latest", gate_key(op.task, config.label))
    published = GatePublication.model_validate_json(canonical_json(raw.unpack()))
    assert published.report == stored
    (report,) = await rows(w, SufficiencyReport)
    assert report.id == stored.id and report.task == op.task
    # Another stored report for the same task, stage and profile is still not this one.
    twin = revise(report, id=w.service.ids.new("suf"))
    async with transaction(w.database.store, ctx) as unit:
        await (await unit.repository(SufficiencyReport)).append(twin, 0)
    spec = published.specification
    changes = (
        ("419.2", revise(published, specification=asdict(replace(spec, revision=2)))),
        ("419.3", revise(published, report=asdict(replace(stored, id=twin.id)))),
    )

    async def publish_gate(value):
        async with transaction(w.database.store, ctx) as unit:
            await (await unit.security()).put("gate-latest", gate_key(op.task, config.label), value)

    with pytest.raises(StorageConflict, match="sufficiency report is no longer current"):
        await driver.drive("RUN-11", unpublished)
    for _, changed in changes:
        await publish_gate(JsonObject(changed.model_dump(mode="json")))
        with pytest.raises(StorageConflict, match="sufficiency report is no longer current"):
            await driver.drive("RUN-11")
    await publish_gate(JsonObject(raw.unpack()))
    # 576.1: a gated stage with no configured predecessor.
    with pytest.raises(StorageConflict, match="This stage has no predecessor"):
        await driver.drive("RUN-16")
    # Control: with the published gate restored, the stage drives again.
    await driver.drive("RUN-11")


async def _model(w, ctx, config, tasks, op, driver, monkeypatch):
    """RUN-13: the model's terminal chunk must be final and observed (604.x)."""
    from dataclasses import replace

    from eaief import Engine
    from eaief.kernel.errors import InvalidValue
    from tests.requirements.examples import revise

    model = _Model(config.model)
    faulty = Engine(replace(config, model=model)).tasks
    await driver.until("RUN-13")
    for change in ({"observation": None}, {"final": False, "validation": None}):
        model.change = lambda chunk, change=change: revise(chunk, **change)
        with pytest.raises(InvalidValue, match="Missing final model observation"):
            await driver.drive("RUN-13", faulty)
    # Control: the configured model's answer advances the same run to its next stage, RUN-18.
    await driver.until("RUN-18")


async def _predecessor(w, ctx, config, tasks, op, driver, monkeypatch):
    """635: a gated stage with a predecessor that this analysis does not handle."""
    from eaief.kernel.errors import InvalidValue

    await driver.until("RUN-18")
    with monkeypatch.context() as patch:
        patch.setattr(tasks.gate.reader, "read", lambda *args: _released())
        with pytest.raises(InvalidValue, match="Unknown analysis stage"):
            await driver.drive("RUN-14")
    # Control: the same cursor drives under its own stage name.
    await driver.drive("RUN-18")


async def _delivery(w, ctx, config, tasks, op, driver, monkeypatch):
    """RUN-21: a newer delivery between preparation and publication (452.1)."""
    from dataclasses import asdict

    from eaief.kernel.errors import MissingRecord, StorageConflict
    from eaief.ports import transaction
    from eaief.ports.delivery_storage import delivery_data
    from eaief.ports.workflow import Step
    from tests.requirements.examples import revise

    with pytest.raises(MissingRecord, match="Delivery unavailable"):
        await tasks.delivered(ctx, op.task)
    await driver.until("RUN-21")
    publish, item = await driver.drive("RUN-21")

    class Rollback(Exception):
        pass

    with pytest.raises(Rollback):
        async with transaction(w.database.store, ctx) as unit:
            step = Step(unit, item.context, item.task, item.run, item.lease.fence)
            data = await delivery_data(unit)
            head = await data.head(op.task)
            assert (await publish(step)).delivery == head
            current = await data.get(head)
            newer = revise(current, revision=head.revision + 1, previous=asdict(head))
            await data.append(newer, "newer", frozenset(), await data.claims(head))
            with pytest.raises(StorageConflict, match="A newer delivery exists"):
                await publish(step)
            raise Rollback
    # Control: the same run then completes and releases its delivery.
    finished, _ = await tasks.workflow.advance(ctx, op.run, driver.lease)
    assert finished.status == "completed"
    assert (await tasks.delivered(ctx, op.task)).disposition == "released"


ANALYSIS_DRIVER_CASES = {
    "run-03-publication": _publication,
    "run-11-gate": _gate,
    "run-13-model": _model,
    "run-14-predecessor": _predecessor,
    "run-21-delivery": _delivery,
}


@pytest.mark.ac("WP13-A2")
@pytest.mark.case("analysis-stage-driver")
@pytest.mark.parametrize("stage", list(ANALYSIS_DRIVER_CASES))
async def test_analysis_stage_driver_refuses_inconsistent_inputs(
    world, tmp_path, monkeypatch, stage
):
    """185.7: the analysis driver refuses at one stage, and the unaltered input then succeeds.

    Ruling 208.4 splits the former single item by stage; each case keeps its own control.
    """

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        from tests.integration.test_budget_ledger import definition

        config, tasks = engine.config, engine.tasks
        op = await tasks.create(ctx, create, prompt, envelope, t.s)
        for level in ("task", "stage", "tenant"):
            await config.calls.ledger.configure(w.request(), definition(w, op.task, level, 3))
        driver = _Driver(w, ctx, tasks, op.run)
        await ANALYSIS_DRIVER_CASES[stage](w, ctx, config, tasks, op, driver, monkeypatch)

    await embedded_analysis(world, "041-positive-statement", tmp_path, interruption=check)


async def _released():
    from types import SimpleNamespace

    return SimpleNamespace(disposition="released")


async def _planning(w, ctx, engine, t, create, prompt, envelope):
    """Create the action task and drive it to its proposal stage."""
    from tests.integration.test_budget_ledger import definition

    op = await engine.tasks.create(ctx, create, prompt, envelope, t.s)
    for level in ("task", "stage", "tenant"):
        await engine.config.calls.ledger.configure(w.request(), definition(w, op.task, level, 20))
    driver = _Driver(w, ctx, engine.tasks, op.run)
    await driver.until("RUN-14")
    return op, driver


@pytest.mark.ac("WP13-A2")
@pytest.mark.case("action-stage-driver")
async def test_action_stage_driver_requires_a_final_recorded_model_answer(world, tmp_path):
    """185.7: planning and the final answer refuse an unfinished or unrecorded model reply."""

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        from dataclasses import asdict, replace

        from eaief import Engine
        from eaief.kernel.errors import InvalidValue
        from eaief.model import ModelObservation
        from eaief.ports import transaction
        from tests.requirements.examples import revise
        from tests.workflow.examples import rows

        model = _Model(engine.config.model)
        faulty = Engine(replace(engine.config, model=model)).tasks
        _, driver = await _planning(w, ctx, engine, t, create, prompt, envelope)
        unfinished = ({"observation": None}, {"final": False, "validation": None})
        for change in unfinished:
            model.change = lambda chunk, change=change: revise(chunk, **change)
            with pytest.raises(InvalidValue, match="Missing planning observation"):
                await driver.drive("RUN-14", faulty)
        # 523.2: the reply differs from the recorded output; 523.1: nothing was recorded.
        model.change = lambda chunk: revise(chunk, text=chunk.text + " ")
        with pytest.raises(InvalidValue, match="Missing recorded plan"):
            await driver.drive("RUN-14", faulty)
        recorded = (await rows(w, ModelObservation))[-1]
        empty = revise(recorded, id=w.service.ids.new("obs"), revision=1, output=None)
        async with transaction(w.database.store, ctx) as unit:
            await (await unit.repository(ModelObservation)).append(empty, 0)
        model.change = lambda chunk: revise(
            chunk, observation=asdict(replace(chunk.observation, id=empty.id, revision=1))
        )
        with pytest.raises(InvalidValue, match="Missing recorded plan"):
            await driver.drive("RUN-14", faulty)
        # 563.x: the final answer after planning is equally required to be final and observed.
        for change in unfinished:
            model.change = lambda chunk, change=change: revise(chunk, **change)
            with pytest.raises(InvalidValue, match="Missing final answer"):
                await driver.drive("RUN-18", faulty)
        # Positive controls: the unaltered provider passes both stages.
        await driver.drive("RUN-18")
        await driver.drive("RUN-14")

    await embedded_analysis(world, "action-unconditional", tmp_path, interruption=check)


@pytest.mark.ac("WP13-A2", "WP13-A6")
@pytest.mark.case("action-agent-proposal")
async def test_delegated_planning_requires_an_agent(world, tmp_path):
    """505.1: a hybrid task under an engine that has no agent proposal for that mode."""

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        from dataclasses import replace

        from eaief import Engine
        from eaief.kernel.config import Settings
        from eaief.kernel.context import ControlMode
        from eaief.kernel.errors import ConfigurationError

        config = engine.config
        controlled = Settings(control_mode=ControlMode.EAIEF_CONTROLLED)
        unassisted = Engine(
            replace(config, settings=controlled, actions=replace(config.actions, agent=None))
        ).tasks
        _, driver = await _planning(w, ctx, engine, t, create, prompt, envelope)
        _, item = await driver.at()
        assert item.task.effective_mode == ControlMode.HYBRID
        with pytest.raises(ConfigurationError, match="Provide an agent proposal"):
            await driver.drive("RUN-14", unassisted)
        await driver.drive("RUN-14")
        assert not sent

    await embedded_analysis(world, "action-risk", tmp_path, interruption=check)


REFERENCE = (
    "supported",
    "041-statement",
    "041-positive-statement",
    "s2-earlier",
    "s2-clarify",
    "s2-missing",
    "action-approved",
)


async def _contents(w):
    """Prompt, specification values and answers the span attributes must never carry."""
    from eaief.model import ModelObservation, OriginalPrompt, TaskSpecification
    from tests.workflow.examples import rows

    found = [prompt.text for prompt in await rows(w, OriginalPrompt)]
    for spec in await rows(w, TaskSpecification):
        found += [str(subject) for subject in spec.subjects]
    found += [seen.output for seen in await rows(w, ModelObservation) if seen.output]
    return [text for text in found if len(text) > 3]


def _search(observer, contents):
    """144.19 over the captured span attributes: identifiers and the closed outcome only."""
    for point in observer.spans:
        dumped = point.model_dump_json()
        assert not [text for text in contents if text in dumped], point.name
        values = point.attributes.unpack()
        assert all(type(values[key]) is int for key in ("iteration", "attempt"))
        assert all(type(values[key]) is str for key in ("task_id", "run_id", "stage", "trace_id"))


@pytest.mark.ac("WP13-A2", "WP13-A9")
@pytest.mark.case("stage-spans-and-notices")
@pytest.mark.parametrize("case", REFERENCE)
async def test_stage_spans_and_notice_types_follow_the_registry(world, tmp_path, monkeypatch, case):
    """210.3.7(a, d) and 211.4: spans and per-stage notice type sets, missing and surplus fail.

    The expected spans come from the pipeline and the scenario's inputs; the expected notice
    types from ``STAGES`` and the stored records of each stage execution.
    """
    from tests.oracles.stage_notices import (
        StageObserver,
        check_no_disappearance,
        check_stage_notices,
        observed_spans,
        reopened_epoch,
        scenario_spans,
    )

    observer = StageObserver(world.database.store, world.ctx).install(monkeypatch)
    await embedded_analysis(world, case, tmp_path)
    epoch = await reopened_epoch(observer)
    assert observed_spans(observer) == scenario_spans(case, epoch)
    assert not observer.inside and observer.open_units == 0
    traces = {point.attributes.unpack()["trace_id"] for point in observer.spans}
    assert traces == {world.ctx.trace_id} or len(traces) == 1
    _search(observer, await _contents(world))
    checked = await check_stage_notices(observer)
    # Every executed stage execution was checked, and nothing else.
    executed = {
        (point.attributes.unpack()["stage"], point.attributes.unpack()["iteration"])
        for point in observer.spans
    }
    intake = {("RUN-01", 0), ("RUN-02", 0)}
    assert set(checked) == (executed - intake) | {("RUN-01+RUN-02", 0)}
    assert "eaief.policy.decided.v1" in await check_no_disappearance(observer)


@pytest.mark.ac("WP13-A3", "WP13-A9")
@pytest.mark.case("stage-spans-restart")
async def test_stage_spans_keep_the_trace_and_stored_attempt_across_restart(
    world, tmp_path, monkeypatch
):
    """210.3.7(b): a worker stopped inside RUN-03 and a new engine that recovers it."""
    from eaief.model import StageCheckpoint
    from tests.oracles.stage_notices import StageObserver
    from tests.workflow.examples import rows

    observer = StageObserver(world.database.store, world.ctx).install(monkeypatch)
    await embedded_analysis(world, "close", tmp_path)
    marks = {(m.stage, m.iteration): m for m in await rows(world, StageCheckpoint)}
    spans = [
        (p.attributes.unpack()["stage"], p.attributes.unpack()["attempt"], p.attributes.unpack())
        for p in observer.spans
    ]
    assert [(stage, values["outcome"]) for stage, _, values in spans] == [
        ("RUN-01", "advanced"),
        ("RUN-02", "advanced"),
        ("RUN-03", "cancelled"),
        ("RUN-03", "advanced"),
    ]
    # Both engines name the original trace and run; the recovered attempt is the stored one.
    assert len({values["trace_id"] for _, _, values in spans}) == 1
    assert len({values["run_id"] for _, _, values in spans}) == 1
    assert spans[-1][1] == marks[("RUN-03", 0)].attempt
    assert not observer.inside


@pytest.mark.ac("WP13-A3", "WP13-A9")
@pytest.mark.case("stage-spans-retry-and-failure")
async def test_stage_spans_record_a_retry_and_a_failed_stage(world, tmp_path, monkeypatch):
    """210.3.7(b): attempt 2 after a retryable failure, then a failed stage by error class."""
    from datetime import timedelta

    from eaief.kernel.errors import InvalidValue
    from eaief.model import ResumeTask, RunTask, StageCheckpoint
    from tests.integration.test_budget_ledger import definition
    from tests.oracles.stage_notices import StageObserver
    from tests.requirements.examples import meta
    from tests.workflow.examples import rows, temporary_failure

    observer = StageObserver(world.database.store, world.ctx).install(monkeypatch)
    secret = "Private failure detail"

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        tasks = engine.tasks
        op = await tasks.create(ctx, create, prompt, envelope, t.s)
        for level in ("task", "stage", "tenant"):
            await engine.config.calls.ledger.configure(
                w.request(), definition(w, op.task, level, 3)
            )
        failures = {
            "RUN-05": [temporary_failure(monkeypatch, secret)],
            "RUN-12": [InvalidValue(secret)],
        }
        original = tasks._drive

        async def faulty(name, item):
            if failures.get(name):
                raise failures[name].pop()
            return await original(name, item)

        tasks._drive = faulty
        first = await tasks.run(ctx, RunTask(**meta(w, "cmd"), task=op.task, idempotency_key="r"))
        assert first.status == "running"
        w.database.clock.advance(timedelta(seconds=5))
        await tasks.recover()
        last = await tasks.run(
            ctx,
            ResumeTask(**meta(w, "cmd"), task=op.task, reason="Retry", idempotency_key="again"),
        )
        if last.status == "running":
            last = await tasks.run(
                ctx, RunTask(**meta(w, "cmd"), task=op.task, idempotency_key="rest")
            )
        assert last.status == "failed", last

    await embedded_analysis(world, "041-positive-statement", tmp_path, interruption=check)
    spans = [
        tuple(p.attributes.unpack()[k] for k in ("stage", "iteration", "attempt", "outcome"))
        for p in observer.spans
    ]
    assert spans == [
        ("RUN-01", 0, 1, "advanced"),
        ("RUN-02", 0, 1, "advanced"),
        ("RUN-03", 0, 1, "advanced"),
        ("RUN-04", 0, 1, "advanced"),
        ("RUN-05", 0, 1, "EAIEFError"),
        ("RUN-05", 0, 2, "advanced"),
        ("RUN-08", 0, 1, "advanced"),
        ("RUN-11", 0, 1, "advanced"),
        ("RUN-12", 0, 1, "InvalidValue"),
    ], spans
    marks = await rows(world, StageCheckpoint)
    assert sorted((m.stage, m.attempt) for m in marks if m.stage == "RUN-05") == [
        ("RUN-05", 1),
        ("RUN-05", 2),
    ]
    _search(observer, [secret, *await _contents(world)])
    assert not observer.inside


@pytest.mark.ac("WP13-A9")
@pytest.mark.case("stage-spans-exporter-faults")
@pytest.mark.parametrize("fault", ["control", "raising", "hanging"])
async def test_a_failing_span_exporter_changes_nothing(world, tmp_path, monkeypatch, fault):
    """210.3.7(e): results, checkpoints and task history equal the control's; spans in control."""
    import anyio

    from eaief.adapters.telemetry import LoggingTelemetry
    from eaief.engine.stages import STAGES
    from eaief.model import StageCheckpoint, Task
    from eaief.services import task_spans
    from tests.oracles.stage_notices import StageObserver, observed_spans, scenario_spans
    from tests.workflow.examples import rows

    observer = StageObserver(world.database.store, world.ctx).install(monkeypatch)
    calls = []
    if fault != "control":

        async def failing(adapter, context, point):
            calls.append(point.name)
            if fault == "raising":
                raise RuntimeError("exporter down")
            await anyio.sleep_forever()

        monkeypatch.setattr(LoggingTelemetry, "span", failing)
        # A short budget keeps the hanging exporter's bounded wait small.
        init = task_spans.StageSpans.__init__
        monkeypatch.setattr(
            task_spans.StageSpans,
            "__init__",
            lambda self, telemetry, clock, seconds, names: init(
                self, telemetry, clock, 0.05, names
            ),
        )
    # The scenario's own oracle checks the delivered result and the completed history.
    await embedded_analysis(world, "041-positive-statement", tmp_path)
    expected = scenario_spans("041-positive-statement")
    marks = Counter(
        (STAGES[m.stage].span, m.iteration, m.attempt) for m in await rows(world, StageCheckpoint)
    )
    assert marks == Counter({key[:3]: n for key, n in expected.items()})
    (task,) = await rows(world, Task)
    assert (task.state, task.outcome) == ("completed", "released")
    if fault == "control":
        assert observed_spans(observer) == expected and not calls
    else:
        assert not observer.spans and len(calls) >= 1
