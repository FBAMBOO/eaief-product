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
async def test_cancel_after_pipeline_change(world, tmp_path, state, actions):
    """A new pipeline must hold mid-action runs even when it has no settlement stage."""

    await embedded_analysis(
        world, "action-approved", tmp_path, exercise=after_upgrade(state, actions)
    )


@pytest.mark.parametrize("waiting", [False, True], ids=["before-review", "review-wait"])
async def test_analysis_upgrade(world, tmp_path, waiting):
    await embedded_analysis(world, "supported", tmp_path, interruption=review(waiting))


@pytest.mark.parametrize("actions", [True, False])
async def test_custom_upgrade(world, tmp_path, actions):
    await embedded_analysis(world, "action-approved", tmp_path, interruption=custom(actions))


async def test_embedded_layout_guard(world, tmp_path):
    from dataclasses import replace

    from eaief import Engine
    from eaief.services.task_layout import ACTIONS, ANALYSIS

    async def check(w, ctx, engine, *args):
        plain = Engine(replace(engine.config, actions=None))
        for built, layout in ((plain, ANALYSIS), (engine, ACTIONS)):
            stages = tuple(stage.name for stage in built.tasks.workflow.stages)
            assert stages == layout.stages, (
                f"Update the {layout.name} layout descriptor for the built pipeline"
            )

    await embedded_analysis(world, "action-approved", tmp_path, interruption=check)


async def test_foreign_analysis_statement_count(world, tmp_path):
    from tests.workflow.read_cost import compare_cost, validating

    await validating(world, tmp_path, compare_cost)
