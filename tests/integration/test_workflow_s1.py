"""S1 statement and abstention for both subject pairs."""

import pytest

from tests.workflow.embedded import embedded_analysis

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A8", "WP13-A9")
@pytest.mark.case("embedded-inspection")
@pytest.mark.parametrize(
    "case", ["041-statement", "041-positive-statement", "041-abstention", "041-positive-abstention"]
)
async def test_embedded_analysis_uses_the_gate_and_one_budgeted_call(world, case, tmp_path):
    await embedded_analysis(world, case, tmp_path)
