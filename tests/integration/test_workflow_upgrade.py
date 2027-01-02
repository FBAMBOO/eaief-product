"""Cancellation of stored histories after a change of pipeline."""

import pytest

from tests.workflow.embedded import embedded_analysis
from tests.workflow.upgrade import after_upgrade, custom, review

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("WP13-A3", "WP13-A4", "WP13-A8"),
    pytest.mark.case("cancel-after-pipeline-change"),
]


@pytest.fixture
def compare_reader(monkeypatch, request):
    """Compare every settlement reached by the original upgrade rows in its own unit."""
    from eaief.kernel.errors import EAIEFError
    from eaief.ports import transaction
    from eaief.services import task_runtime, task_settlement, workflow
    from tests.oracles import settlement
    from tests.workflow import upgrade

    calls = 0

    async def checked(unit, run, task):
        nonlocal calls
        calls += 1
        try:
            expected = await settlement.disposition(unit, run, task)
        except EAIEFError as original:
            with pytest.raises(type(original)) as raised:
                await task_settlement.disposition(unit, run, task)
            assert type(raised.value) is type(original) and raised.value.args == original.args
            raise raised.value from None
        actual = await task_settlement.disposition(unit, run, task)
        assert actual == expected
        return actual

    # The blocked and awaiting-approval controls can cancel without consulting
    # settlement. Also compare the first stored position in those cases.
    position = upgrade.position

    async def compare_position(w, op, **kwargs):
        run, task, operation = await position(w, op, **kwargs)
        if not calls:
            async with transaction(w.database.store, w.ctx, write=False) as unit:
                await checked(unit, run, task)
        return run, task, operation

    monkeypatch.setattr(upgrade, "position", compare_position)
    monkeypatch.setattr(task_runtime, "disposition", checked)
    monkeypatch.setattr(workflow, "disposition", checked)
    yield compare_position
    assert calls
    request.node.user_properties.append(("settlement_comparisons", calls))


@pytest.mark.parametrize(
    ("state", "actions"),
    [
        ("reversed", False),
        ("stopped", False),
        ("refused", False),
        ("settled", False),
        ("executing", True),
        ("cancel_requested", True),
        ("reconciling", True),
        ("validating", True),
        ("blocked", True),
        ("awaiting_approval", True),
        pytest.param("reconciling", False, id="reconciling-disabled"),
        pytest.param("validating", False, id="validating-disabled"),
    ],
)
async def test_cancel_after_pipeline_change(world, tmp_path, compare_reader, state, actions):
    """A new pipeline must hold mid-action runs even when it has no settlement stage."""

    await embedded_analysis(
        world, "action-approved", tmp_path, exercise=after_upgrade(state, actions)
    )


@pytest.mark.parametrize("waiting", [False, True], ids=["before-review", "review-wait"])
async def test_analysis_upgrade(world, tmp_path, compare_reader, waiting):
    await embedded_analysis(world, "supported", tmp_path, interruption=review(waiting))


@pytest.mark.parametrize("actions", [True, False])
async def test_custom_upgrade(world, tmp_path, compare_reader, actions):
    await embedded_analysis(world, "action-approved", tmp_path, interruption=custom(actions))


async def test_embedded_layout_guard(world, tmp_path, compare_reader):
    from dataclasses import replace

    from eaief import Engine
    from eaief.services.task_layout import ACTIONS, ANALYSIS

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        plain = Engine(replace(engine.config, actions=None))
        for built, layout in ((plain, ANALYSIS), (engine, ACTIONS)):
            stages = tuple(stage.name for stage in built.tasks.workflow.stages)
            assert stages == layout.stages, (
                f"Update the {layout.name} layout descriptor for the built pipeline"
            )

        op = await engine.tasks.create(ctx, create, prompt, envelope, t.s)
        await compare_reader(w, op)

    await embedded_analysis(world, "action-approved", tmp_path, interruption=check)


async def test_foreign_analysis_statement_count(world, tmp_path):
    from tests.workflow.read_cost import compare_cost, validating

    await validating(world, tmp_path, compare_cost)


async def test_analysis_matches_ordered_reader_on_altered_histories(world, tmp_path):
    from tests.workflow.read_cost import altered_histories, validating

    await validating(world, tmp_path, altered_histories)
