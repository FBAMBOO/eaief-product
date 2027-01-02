"""Recognise embedded checkpoints without consulting or driving the replacement pipeline."""

from dataclasses import dataclass, replace
from itertools import pairwise

from eaief.kernel.canonical import digest
from eaief.kernel.errors import MissingRecord, StorageConflict
from eaief.model import (
    CreateTask,
    OriginalPrompt,
    RequestEnvelope,
    StageCheckpoint,
    Task,
    WorkflowRun,
)
from eaief.ports import SecurityUnit
from eaief.ports.workflow_storage import workflow_data
from eaief.services.requirements.store import reference


@dataclass(frozen=True)
class Layout:
    """One historical stage order and the roles declared by its settlement stage."""

    name: str
    number: int
    stages: tuple[str, ...]
    roles: tuple[str, str, str] | None = None


_START = ("RUN-01", "RUN-02", "RUN-03", "RUN-04", "RUN-05", "RUN-08", "RUN-11", "RUN-12", "RUN-13")
_END = ("RUN-18", "RUN-19", "RUN-20", "RUN-21")
ANALYSIS = Layout("analysis", 1, _START + _END)
ACTIONS = Layout(
    "actions",
    1,
    (*_START, "RUN-14", "RUN-15", "RUN-16", "RUN-17", *_END),
    ("RUN-14", "RUN-16", "RUN-17"),
)
LAYOUTS = (ANALYSIS, ACTIONS)
_RETURNS = frozenset(
    ("RUN-08", "RUN-11", "RUN-12", "RUN-13", "RUN-14", "RUN-15", "RUN-17", "RUN-18", "RUN-19")
)
INCOMPATIBLE = "Incompatible pipeline."


@dataclass(frozen=True)
class History:
    """A validated layout and the committed checkpoints of the current round."""

    layout: Layout
    steps: dict[str, StageCheckpoint]


def _require(condition: bool) -> None:
    if not condition:
        raise StorageConflict(INCOMPATIBLE)


async def recognise(unit: SecurityUnit, run: WorkflowRun, task: Task) -> History:
    """Reject incomplete, unbound and custom chains, including lookalike suffixes."""
    try:
        return await _chain(unit, run, task)
    except MissingRecord as exc:
        raise StorageConflict(INCOMPATIBLE) from exc


async def _chain(unit: SecurityUnit, run: WorkflowRun, task: Task) -> History:
    anchor = replace(reference(run), revision=1)
    data = await workflow_data(unit)
    checkpoints = await unit.repository(StageCheckpoint)
    marks: dict[int, StageCheckpoint] = {}
    for name in dict.fromkeys(name for layout in LAYOUTS for name in layout.stages):
        for target in await data.steps(anchor, name):
            step = await checkpoints.get(target)
            _require(step.stage == name and step.run == anchor and step.sequence not in marks)
            marks[step.sequence] = step
    _require(1 in marks and 2 in marks and run.task == reference(task) and task.run == anchor)
    first, second = marks[1], marks[2]
    _require(bool(first.inputs))
    command = await (await unit.repository(CreateTask)).get(first.inputs[0][0])
    prompt = await (await unit.repository(OriginalPrompt)).get(command.prompt)
    request = await (await unit.repository(RequestEnvelope)).get(task.request)
    _require(
        command.request == task.request
        and request.prompt == command.prompt
        and request.principal == run.principal
    )
    for mark, before, after in ((first, command, prompt), (second, prompt, request)):
        _require(
            mark.stage == _START[mark.sequence - 1]
            and mark.next_stage == _START[mark.sequence]
            and mark.outcome == "advanced"
            and mark.iteration == 0
            and mark.attempt == 1
            and mark.inputs == ((reference(before), before.digest),)
            and mark.outputs == ((reference(after), after.digest),)
        )

    runs = await (await unit.repository(WorkflowRun)).history(run.id)
    tasks = {reference(t): t for t in await (await unit.repository(Task)).history(task.id)}
    _require(len(runs) == run.revision and runs[-1] == run and max(marks) < run.revision)
    index = await unit.idempotency("workflow.stage")
    candidates = list(LAYOUTS)
    active: dict[str, StageCheckpoint] = {}
    for prior, current in pairwise(runs[2:]):
        _require(
            prior.task in tasks
            and current.task in tasks
            and prior.pipeline_digest == run.pipeline_digest
        )
        old, new = tasks[prior.task], tasks[current.task]
        if prior.revision not in marks:
            # Reopening a blocked task and requesting cancellation publish no checkpoint.
            if old.state == "blocked" and new.state == "enriching" and current.cursor == 4:
                active.clear()
                continue
            _require(
                old.state == "executing"
                and new.state == "cancel_requested"
                and current.cursor == prior.cursor
            )
            continue
        step = marks[prior.revision]
        candidates = [
            layout
            for layout in candidates
            if prior.cursor < len(layout.stages)
            and layout.stages[prior.cursor] == step.stage
            and current.cursor < len(layout.stages)
            and layout.stages[current.cursor] == step.next_stage
        ]
        _require(
            bool(candidates)
            and step.attempt == prior.attempt
            and step.inputs == ((reference(old), old.digest),)
            and bool(step.outputs)
            and step.outputs[0] == (reference(new), new.digest)
        )
        if step.outcome == "retry":
            _require(current.cursor == prior.cursor and current.attempt == prior.attempt + 1)
            continue
        bound = await index.lookup(digest([run.id, step.stage, step.iteration]))
        _require(
            bound is not None
            and bound.fingerprint == step.digest
            and bound.result == reference(step)
        )
        _require(step.outcome in ("advanced", "waiting") and current.attempt == 1)
        active[step.stage] = step
        if current.cursor == 4 and step.stage in _RETURNS:
            active.clear()
        elif step.stage == "RUN-15" and step.outcome == "waiting":
            _require(current.cursor == prior.cursor)
        else:
            _require(current.cursor == prior.cursor + 1)
    _require(len(candidates) == 1)
    return History(candidates[0], active)
