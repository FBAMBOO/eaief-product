"""Rulings 210.3.7 and 211.4: stage spans and per-stage notice type sets.

The observed side is a test-only instrument at the outbox append, the stage driver's
step (``LocalWorkflow._resume`` and the stage wrapper), the adapter calls that run a
stage (``advance``, ``resume`` and ``tick``) and intake ``begin`` and ``finish``.
The expected side comes from ``STAGES``, the pipeline and the scenario.
Whether a branch key holds, and which edges a stage took, is decided from stored
records other than the outbox: new or revised aggregates between the two ends of one
stage execution. Nothing here reads the outbox or an earlier run.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field

import anyio
import anyio.lowlevel

from eaief.engine.stages import STAGES
from eaief.kernel.refs import Ref
from eaief.model import (
    Approval,
    Conflict,
    Execution,
    Gap,
    ModelObservation,
    Plan,
    PolicyDecision,
    Receipt,
    Requirement,
    Reservation,
    SufficiencyReport,
    Task,
    Validation,
)
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.ports.delivery_storage import delivery_data
from tests.oracles.workflow_history import ANALYSIS, action_stages

KINDS = (
    Task,
    SufficiencyReport,
    Gap,
    Reservation,
    ModelObservation,
    Plan,
    Validation,
    Receipt,
    PolicyDecision,
    Approval,
    Execution,
    Conflict,
    Requirement,
)
INTAKE = "RUN-01+RUN-02"
SPAN_KEYS = {"task_id", "run_id", "stage", "iteration", "attempt", "outcome", "trace_id"}


@dataclass
class Snapshot:
    revisions: dict[str, dict[str, int]]
    packages: frozenset[Ref] = frozenset()
    deliveries: frozenset[Ref] = frozenset()


@dataclass
class Window:
    key: tuple[str, int]
    task: Ref | None
    before: Snapshot
    after: Snapshot | None = None
    prepared: bool = False
    observed: set[str] = field(default_factory=set)


@dataclass
class Facts:
    keys: set[str]
    edges: set[str]
    created: dict[str, list[object]]


class StageObserver:
    """Attribute each appended notice to the stage execution, intake or host call."""

    def __init__(self, store, ctx):
        self.store, self.ctx = store, ctx
        self.window: Window | None = None
        self.windows: list[Window] = []
        self.host: list[str] = []
        self.first: Snapshot | None = None
        self.task: Ref | None = None
        self.spans = []
        self.open_units = 0
        self.inside: list[str] = []
        # 217.3.1: adapter calls in progress, whether one of them has entered a stage, the
        # exports in progress, and every export started or pending inside such a call.
        self.calls = 0
        self.in_stage = False
        self.exporting = 0
        self.staged: list[str] = []

    async def snapshot(self, task: Ref | None) -> Snapshot:
        with anyio.CancelScope(shield=True):
            async with transaction(self.store, self.ctx, write=False) as unit:
                revisions = {
                    kind.__name__: {
                        row.id: row.revision for row in await (await unit.repository(kind)).list()
                    }
                    for kind in KINDS
                }
                if task is None:
                    return Snapshot(revisions)
                packages = await (await context_data(unit)).versions(task)
                deliveries = await (await delivery_data(unit)).versions(task)
        return Snapshot(revisions, frozenset(packages), frozenset(deliveries))

    async def within(self, key, task, call):
        if task is not None:
            self.task = task
        window = Window(key, task, await self.snapshot(task))
        self.window = window
        try:
            return await call()
        finally:
            self.window = None
            window.after = await self.snapshot(task or self.task)
            self.windows.append(window)

    def install(self, patch):
        from eaief.adapters.storage import SQLStore, SQLUnit
        from eaief.adapters.storage.outbox import EventQueue
        from eaief.adapters.telemetry import LoggingTelemetry
        from eaief.adapters.workflow.local import Local as LocalWorkflow
        from eaief.services.task_intake import TaskIntake
        from eaief.services.task_runtime import Tasks

        observer = self
        append = EventQueue.append

        async def appended(queue, event):
            await append(queue, event)
            if observer.window is not None:
                observer.window.observed.add(event.type)
            elif observer.first is not None:
                observer.host.append(event.type)

        resume = LocalWorkflow._resume

        def adapter_call(method):
            async def call(local, *args, **kwargs):
                observer.calls += 1
                try:
                    return await method(local, *args, **kwargs)
                finally:
                    observer.calls -= 1
                    if not observer.calls:
                        observer.in_stage = False

            return call

        async def resuming(local, pos, run, lease, epoch):
            # A stage is entered only through an adapter call this observer wraps.
            assert observer.calls, "stage entered outside advance, resume or tick"
            if observer.exporting:
                observer.staged.append("pending at stage entry")
            observer.in_stage = True
            stage = local.stages[pos.run.cursor]
            iteration = stage.iteration
            if stage.prepare is not None:
                iteration += pos.task.specification.revision - 1 + epoch
            if stage.resume_question:
                iteration = iteration * 2 + int(pos.run.waiting is not None)
            task = Ref("task", pos.task.id, 1, pos.task.tenant)
            return await observer.within(
                (stage.name, iteration), task, lambda: resume(local, pos, run, lease, epoch)
            )

        drive = Tasks._drive

        async def driving(tasks, name, item):
            if observer.window is not None:
                observer.window.prepared = True
            return await drive(tasks, name, item)

        begin, finish = TaskIntake.begin, TaskIntake.finish

        async def beginning(intake, *args, **kwargs):
            if observer.first is None:
                observer.first = await observer.snapshot(None)
            return await observer.within((INTAKE, 0), None, lambda: begin(intake, *args, **kwargs))

        async def finishing(intake, ctx, binding, **kwargs):
            return await observer.within(
                ("RUN-03", 0), binding.task, lambda: finish(intake, ctx, binding, **kwargs)
            )

        opened = SQLStore._begin

        async def counted(store, *args, **kwargs):
            unit = await opened(store, *args, **kwargs)
            observer.open_units += 1
            unit._observed_open = True
            return unit

        def closing(method):
            async def close(unit):
                try:
                    await method(unit)
                finally:
                    if getattr(unit, "_observed_open", False):
                        unit._observed_open = False
                        observer.open_units -= 1

            return close

        async def span(adapter, context, point):
            if observer.open_units:
                # 210.3.5: an exporter awaited while a store transaction is open.
                observer.inside.append(point.name)
            # 217.3.1: no export starts, or is still pending, between a stage's entry and
            # the return of the adapter call that entered it.
            observer.exporting += 1
            try:
                if observer.in_stage:
                    observer.staged.append(point.name)
                await anyio.lowlevel.checkpoint()
                if observer.in_stage:
                    observer.staged.append(point.name)
            finally:
                observer.exporting -= 1
            observer.spans.append(point)

        patch.setattr(EventQueue, "append", appended)
        patch.setattr(LocalWorkflow, "_resume", resuming)
        for name in ("advance", "resume", "tick"):
            patch.setattr(LocalWorkflow, name, adapter_call(getattr(LocalWorkflow, name)))
        patch.setattr(Tasks, "_drive", driving)
        patch.setattr(TaskIntake, "begin", beginning)
        patch.setattr(TaskIntake, "finish", finishing)
        patch.setattr(SQLStore, "_begin", counted)
        patch.setattr(SQLUnit, "commit", closing(SQLUnit.commit))
        patch.setattr(SQLUnit, "rollback", closing(SQLUnit.rollback))
        patch.setattr(LoggingTelemetry, "span", span)
        return self

    async def facts(self, before: Snapshot, after: Snapshot) -> Facts:
        """Branch keys, edges and new records from stored records between two snapshots."""
        keys: set[str] = set()
        edges: set[str] = set()
        created: dict[str, list[object]] = defaultdict(list)
        revised: dict[str, list[object]] = defaultdict(list)
        async with transaction(self.store, self.ctx, write=False) as unit:
            for kind in KINDS:
                old, new = before.revisions[kind.__name__], after.revisions[kind.__name__]
                repo = await unit.repository(kind)
                for identity, revision in new.items():
                    start = old.get(identity, 0)
                    if revision == start:
                        continue
                    history = await repo.history(identity)
                    if start == 0:
                        created[kind.__name__].append(history[0])
                    for row in history[start:revision]:
                        revised[kind.__name__].append(row)
                        prior = history[row.revision - 2] if row.revision > 1 else None
                        if kind is Task and prior and prior.state != row.state:
                            edges.add(f"eaief.task.{prior.state}_to_{row.state}.v1")
                        if kind is Approval:
                            source = prior.state.value if prior else "pending"
                            edges.add(f"eaief.approval.{source}_to_{row.state.value}.v1")
                        if kind is Execution and prior and prior.state != row.state:
                            edges.add(
                                f"eaief.execution.{prior.state.value}_to_{row.state.value}.v1"
                            )
            released = False
            if after.deliveries - before.deliveries:
                data = await delivery_data(unit)
                for ref in after.deliveries - before.deliveries:
                    released |= (await data.get(ref)).disposition in ("released", "qualified")
        if any(row.effect == "deny" for row in created["PolicyDecision"]):
            keys.add("denied")
        for key, kind in (
            ("task_created", "Task"),
            ("report_stored", "SufficiencyReport"),
            ("gap_stored", "Gap"),
            ("observation_stored", "ModelObservation"),
            ("plan_stored", "Plan"),
            ("receipt_stored", "Receipt"),
        ):
            if created[kind]:
                keys.add(key)
        if revised["Reservation"]:
            keys.add("ledger_changed")
        if after.packages - before.packages:
            keys.add("package_stored")
        if any(row.target.kind == "plan" for row in created["Validation"]):
            keys.add("plan_validated")
        if released:
            keys.add("released")
        return Facts(keys, edges, created)


def expected(names, keys, edges):
    """The row's notices, its branch notices whose keys hold and the edges it may take."""
    types: set[str] = set()
    for name in names:
        row = STAGES[name]
        types |= set(row.notices)
        types |= {kind for key, kind in row.branches if key in keys}
        types |= {edge for edge in edges if edge.split(".")[1] in row.edges}
    return types


async def check_stage_notices(observer: StageObserver):
    """211.4: per stage execution, observed type set == declared, missing and surplus fail."""
    units: dict[tuple[str, int], list[Window]] = defaultdict(list)
    for window in observer.windows:
        if window.prepared or window.key[0] in (INTAKE, "RUN-03"):
            units[window.key].append(window)
    checked = {}
    for key, windows in units.items():
        keys: set[str] = set()
        edges: set[str] = set()
        observed: set[str] = set()
        for window in windows:
            found = await observer.facts(window.before, window.after)
            keys |= found.keys
            edges |= found.edges
            observed |= window.observed
        names = ("RUN-01", "RUN-02") if key[0] == INTAKE else (key[0],)
        declared = expected(names, keys, edges)
        assert observed == declared, (key, sorted(observed - declared), sorted(declared - observed))
        checked[key] = (sorted(keys), sorted(observed))
    return checked


# The accepted design table's types and the stored record that makes each condition hold.
def _design(facts: Facts) -> dict[str, bool]:
    created = facts.created
    return {
        "eaief.policy.decided.v1": bool(created["PolicyDecision"]),
        "eaief.audit.denied.v1": "denied" in facts.keys,
        "eaief.validation.completed.v1": any(
            row.target.kind != "plan" for row in created["Validation"]
        ),
        "eaief.task.received.v1": "task_created" in facts.keys,
        "eaief.model.invoked.v1": "observation_stored" in facts.keys,
        "eaief.budget.changed.v1": "ledger_changed" in facts.keys,
        "eaief.requirement.changed.v1": bool(created["Requirement"]),
        "eaief.gap.changed.v1": "gap_stored" in facts.keys,
        "eaief.gate.evaluated.v1": "report_stored" in facts.keys,
        "eaief.conflict.opened.v1": bool(created["Conflict"]),
        "eaief.context.projected.v1": "package_stored" in facts.keys,
        "eaief.plan.proposed.v1": "plan_stored" in facts.keys,
        "eaief.plan.validated.v1": "plan_validated" in facts.keys,
        "eaief.receipt.observed.v1": "receipt_stored" in facts.keys,
        "eaief.result.released.v1": "released" in facts.keys,
    }


async def check_no_disappearance(observer: StageObserver):
    """211.2.6: every design-table type whose condition holds appears in the task history."""
    assert observer.first is not None and observer.task is not None
    whole = await observer.facts(observer.first, await observer.snapshot(observer.task))
    seen = set(observer.host).union(*(window.observed for window in observer.windows))
    holds = {kind for kind, condition in _design(whole).items() if condition} | whole.edges
    assert holds <= seen, sorted(holds - seen)
    return sorted(holds)


def _route(stages, iteration, final="completed", **outcomes):
    return [
        (
            stage,
            iteration,
            outcomes.get(stage.replace("-", "_"), final if stage == "RUN-21" else "advanced"),
        )
        for stage in stages
    ]


def scenario_spans(case, epoch=1):
    """210.3.7(a): the expected (name, iteration, attempt, outcome) multiset of a scenario.

    Derived from the pipeline and what the scenario's inputs make the task do: wait for
    an answer or an approval, stop blocked, or finish. The attempt is always the first.
    """
    if case == "s2-clarify":
        # The missing confirmation suspends at RUN-11; RUN-12 closes the answered question
        # and the revised specification restarts at RUN-05 in iteration 1.
        route = _route(ANALYSIS[:8], 0, RUN_11="waiting", RUN_12="closing")
        route += _route(ANALYSIS[4:], 1)
    elif case == "s2-missing":
        # The unavailable metric blocks at RUN-11; the reopened run repeats 05, 08 and 11
        # in the iteration the driver stored when it reopened the run (its revision then).
        route = _route(ANALYSIS[:7], 0) + _route(ANALYSIS[4:7], epoch)
    elif case.startswith("action-"):
        stages = action_stages(True)
        first = stages.index("RUN-15")
        route = _route(stages[:first], 0)
        route += [("RUN-15", 0, "waiting"), ("RUN-15", 1, "advanced")]
        route += _route(stages[first + 2 :], 0)
    else:
        route = _route(ANALYSIS, 0)
    return Counter(
        (STAGES[stage].span, iteration, 1, outcome) for stage, iteration, outcome in route
    )


def observed_spans(observer: StageObserver):
    for point in observer.spans:
        attributes = point.attributes.unpack()
        assert set(attributes) == SPAN_KEYS, attributes
        assert point.name == STAGES[attributes["stage"]].span
        assert isinstance(point.value, float) and point.value >= 0
    return Counter(
        (
            point.name,
            point.attributes.unpack()["iteration"],
            point.attributes.unpack()["attempt"],
            point.attributes.unpack()["outcome"],
        )
        for point in observer.spans
    )


async def reopened_epoch(observer: StageObserver):
    """The run revision the driver stored when the observed task's run was reopened, or 1."""
    from eaief.adapters.workflow.local import _epoch

    assert observer.task is not None
    async with transaction(observer.store, observer.ctx, write=False) as unit:
        (task, *_) = (await (await unit.repository(Task)).history(observer.task.id))[::-1]
        return await _epoch(unit, task.run.id) or 1
