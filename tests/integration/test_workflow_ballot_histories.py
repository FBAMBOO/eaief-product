"""Ordinary approval histories after a wake has recorded the ballot result (rulings 201.4.1, 203.5.1).

Moved whole from ``test_workflow_ballots.py`` into the ``workflow-receipts`` part (ruling 204.4).
"""

import pytest

from tests.workflow.embedded import embedded_analysis

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A5", "WP13-A9")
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
