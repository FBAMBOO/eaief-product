"""Check host stage spans and the registry against the notices each workflow emits."""

from collections import Counter

import pytest

from tests.workflow.embedded import embedded_analysis

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


REFERENCE = (
    "supported",
    "041-statement",
    "041-positive-statement",
    "s2-earlier",
    "s2-clarify",
    "s2-missing",
    "action-approved",
)


def _strings(value):
    """Every string in a JSON value, keys included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


async def _contents(w):
    """Prompt, specification text and answers the span attributes must never carry."""
    from eaief.model import ModelObservation, OriginalPrompt, TaskSpecification
    from tests.workflow.examples import rows

    found = [prompt.text for prompt in await rows(w, OriginalPrompt)]
    for spec in await rows(w, TaskSpecification):
        found += [spec.objective, *spec.subjects, *spec.constraints, *spec.criteria]
        found += [ambiguity.question for ambiguity in spec.ambiguities]
        if spec.fields is not None:
            found += list(_strings(spec.fields.unpack()))
    found += [seen.output for seen in await rows(w, ModelObservation) if seen.output]
    return [str(text) for text in found if len(str(text)) > 3]


def _search(observer, contents):
    """144.19 over the captured span attributes: identifiers and the closed outcome only.

    Each attribute key and string value is searched as it is, and the serialised point as
    well, so neither an extra attribute nor JSON escaping can carry task text past it.
    """
    for point in observer.spans:
        values = point.attributes.unpack()
        carried = [point.model_dump_json(), *_strings(values)]
        assert not [text for text in contents if any(text in item for item in carried)], point.name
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
    # F-6.3: the content search stands on its own, before the attribute key set is checked.
    _search(observer, await _contents(world))
    epoch = await reopened_epoch(observer)
    assert observed_spans(observer) == scenario_spans(case, epoch)
    assert not observer.inside and observer.open_units == 0
    # 217.3.1: no export started or was pending between a stage's entry and the return of
    # the adapter call that entered it; the spans above were all exported after it.
    assert not observer.staged and observer.calls == 0
    traces = {point.attributes.unpack()["trace_id"] for point in observer.spans}
    assert traces == {world.ctx.trace_id} or len(traces) == 1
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
    assert not observer.inside and not observer.staged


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
    assert not observer.inside and not observer.staged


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


@pytest.mark.ac("WP13-A9")
@pytest.mark.case("stage-spans-call-budget")
async def test_one_engine_call_waits_for_its_spans_once_within_one_budget(
    world, tmp_path, monkeypatch
):
    """217.3.2 and 217.4.3: with a hanging exporter, one engine call flushes once and every
    export it awaits ends at the deadline that call's single budget set."""
    import anyio

    from eaief.adapters.telemetry import LoggingTelemetry
    from eaief.model import RunTask, Task
    from eaief.services import task_spans
    from tests.integration.test_budget_ledger import definition
    from tests.requirements.examples import meta
    from tests.workflow.examples import rows

    budget = 0.2
    flushes: list[tuple[int, float]] = []
    exports: list[tuple[float, float]] = []

    async def hanging(adapter, context, point):
        exports.append((anyio.current_time(), anyio.current_effective_deadline()))
        await anyio.sleep_forever()

    flush = task_spans.StageSpans.flush

    async def counted(self):
        flushes.append((len(self._pending), anyio.current_time()))
        await flush(self)

    init = task_spans.StageSpans.__init__
    monkeypatch.setattr(LoggingTelemetry, "span", hanging)
    monkeypatch.setattr(task_spans.StageSpans, "flush", counted)
    monkeypatch.setattr(
        task_spans.StageSpans,
        "__init__",
        lambda self, telemetry, clock, seconds, names: init(self, telemetry, clock, budget, names),
    )

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        tasks = engine.tasks
        op = await tasks.create(ctx, create, prompt, envelope, t.s)
        for level in ("task", "stage", "tenant"):
            await engine.config.calls.ledger.configure(
                w.request(), definition(w, op.task, level, 1)
            )
        flushes.clear()
        exports.clear()
        done = await tasks.run(ctx, RunTask(**meta(w, "cmd"), task=op.task, idempotency_key="r"))
        assert done.status == "completed", done

    await embedded_analysis(world, "041-positive-statement", tmp_path, interruption=check)
    # One flush for the whole call, holding every stage the call ran (RUN-03 to RUN-21).
    assert [pending for pending, _ in flushes] == [11], flushes
    (started,) = [at for _, at in flushes]
    # The hang spends the budget on the first span; the rest are dropped, not awaited.
    assert len(exports) == 1, exports
    # Its deadline is the one this flush set: one budget from the call's single flush.
    assert all(started + budget <= deadline <= entered + budget for entered, deadline in exports), (
        started,
        exports,
    )
    (task,) = await rows(world, Task)
    assert (task.state, task.outcome) == ("completed", "released")
