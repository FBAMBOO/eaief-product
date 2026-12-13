"""Ballot outcomes at the task boundary."""

import pytest

from tests.workflow.embedded import embedded_analysis

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


@pytest.mark.case("approval-steps")
@pytest.mark.parametrize(
    "case",
    [
        "action-no votes",
        "action-one of three",
        "action-self approval",
        "action-expired ballot",
        "action-veto",
    ],
)
async def test_action_at_the_task_boundary(world, tmp_path, case):
    await embedded_analysis(world, case, tmp_path)
