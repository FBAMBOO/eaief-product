"""Real process loss across committed pipeline stages and instrument submission."""

import pytest

from eaief.engine.runtime import ANALYSIS
from eaief.engine.stages import STAGES
from tests.oracles.workflow_history import action_stages
from tests.workflow.embedded import embedded_analysis
from tests.workflow.interruptions import chain

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A3", "WP13-A8")
@pytest.mark.case("kill-at-submission")
async def test_recover_after_broker_observed_submission(world, tmp_path):
    from tests.workflow.dispatch import interrupted_submission

    await embedded_analysis(world, "action-crash", tmp_path, exercise=interrupted_submission)


# These operations belong to a retrieval round, not independent commits.
ROUND_INTERNAL = {
    name for name, stage in STAGES.items() if stage.phase == "enrichment" and name not in ANALYSIS
}
ROUND_STOPS = tuple(name for name in STAGES if name in ROUND_INTERNAL)
ROUTE = tuple(name for name in STAGES if name not in ROUND_INTERNAL)
SEGMENTS = tuple(ROUTE[i : i + 4] for i in range(0, len(ROUTE), 4))


@pytest.mark.ac("WP13-A2", "WP13-A3")
@pytest.mark.case("kill-coverage")
def test_registry_has_a_stop_for_each_durable_stage():
    covered = tuple(stage for segment in SEGMENTS for stage in segment)
    assert covered == action_stages(False)
    assert set(STAGES) == set(covered) | set(ROUND_STOPS)
    assert all(STAGES[n].phase == "enrichment" for n in ROUND_INTERNAL)


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("chain-interruptions")
@pytest.mark.parametrize("segment", [(), *SEGMENTS], ids=["control", *(s[0] for s in SEGMENTS)])
async def test_resume_full_pipeline(world, tmp_path, segment):
    await embedded_analysis(world, "action-unconditional", tmp_path, interruption=chain(segment))


@pytest.mark.ac("WP13-A3", "WP13-A7")
@pytest.mark.case("recompute-between-checkpoints")
@pytest.mark.parametrize("stops", [(), ROUND_STOPS], ids=["baseline", "interrupted"])
async def test_retrieve_once_across_round_interruptions(world, tmp_path, stops):
    await embedded_analysis(
        world,
        "action-unconditional",
        tmp_path,
        retrieve=True,
        interruption=chain(("RUN-08",) if stops else (), internal=stops),
    )


@pytest.mark.ac("WP13-A3", "WP13-A8")
@pytest.mark.case("kill-compensated-replan")
async def test_compensated_replan_is_atomic(world, tmp_path):
    from tests.workflow.reversal import reversal

    await embedded_analysis(world, "action-different", tmp_path, exercise=reversal("kill"))
