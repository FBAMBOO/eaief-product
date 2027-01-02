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


def test_embedded_layout_guard():
    """New stage lists need a new descriptor, leaving historical ones intact."""
    from eaief.engine.runtime import ANALYSIS
    from eaief.services.task_layout import ACTIONS
    from eaief.services.task_layout import ANALYSIS as plain

    assert ANALYSIS == plain.stages
    assert ACTIONS.stages == tuple(sorted((*ANALYSIS, "RUN-14", "RUN-15", "RUN-16", "RUN-17")))
