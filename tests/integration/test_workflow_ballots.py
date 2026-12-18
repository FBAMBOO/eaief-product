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


@pytest.mark.case("ballot-guards")
async def test_action_ballot_belongs_to_current_request(world, tmp_path):
    from tests.workflow.planning_checks import ballot

    await embedded_analysis(world, "action-approved", tmp_path, exercise=ballot)


@pytest.mark.case("S4")
@pytest.mark.parametrize(
    "change",
    [
        "expired authority",
        "successor",
        "policy",
        "deny",
        "egress",
        "budget",
        "descriptor",
        "revoke",
    ],
)
async def test_approval_no_longer_suffices_at_broker_entry(world, tmp_path, change):
    from tests.workflow.submission import submission

    await embedded_analysis(world, "action-" + change, tmp_path, exercise=submission)


@pytest.mark.case("ballot-history")
@pytest.mark.parametrize(
    "name",
    [
        pytest.param("a", id="consumed"),
        pytest.param("b", id="expired"),
        pytest.param("c", id="rejected after quorum"),
        pytest.param("d", id="approval withdrawn"),
        pytest.param("e", id="further ballot"),
        pytest.param("f", id="wake records a rejection"),
        pytest.param("public", id="consumed then resumed"),
    ],
)
async def test_recorded_ballot_follows_ordinary_histories(world, tmp_path, name):
    """A recorded ballot result never refuses an approval history the services produce."""
    from tests.workflow.ballot_histories import EXPECTED, history

    trail = []
    await embedded_analysis(world, "action-approved", tmp_path, exercise=history(name, trail))
    assert trail == EXPECTED[name]
