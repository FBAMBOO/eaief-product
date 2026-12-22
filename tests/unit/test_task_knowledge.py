"""Where an open task returns when an item it used is stopped (229.31, 231.11)."""

import pytest

from eaief.kernel.errors import IllegalTransition
from eaief.model import TaskState
from eaief.model.state_machines import transition
from eaief.ports.workflow import Advance
from eaief.services.task_knowledge import ROUTED, reevaluation
from eaief.services.task_runtime import RETURNS
from tests.oracles.workflow_history import ANALYSIS, action_stages

pytestmark = [
    pytest.mark.unit,
    pytest.mark.ac("AC-15"),
    pytest.mark.case("knowledge-stop-task-states"),
]
S = TaskState
NEW_ITERATION = Advance(replan=True)
BY_EDGE = Advance(S.ENRICHING, replan=True)
EXPECTED = {
    S.RECEIVED: None,
    S.SCOPED: BY_EDGE,
    S.ENRICHING: NEW_ITERATION,
    S.WAITING_HUMAN: BY_EDGE,
    S.BLOCKED: BY_EDGE,
    S.PLANNING: BY_EDGE,
    S.AWAITING_APPROVAL: BY_EDGE,
    S.EXECUTING: None,
    S.VALIDATING: BY_EDGE,
    S.RETRY_WAIT: NEW_ITERATION,
    S.CANCEL_REQUESTED: None,
    S.RECONCILING: None,
    S.COMPLETED: None,
    S.PARTIAL: None,
    S.FAILED: None,
    S.CANCELLED: None,
    S.ARCHIVED: None,
}


def test_every_task_state_has_a_declared_answer():
    assert set(EXPECTED) == set(TaskState)


@pytest.mark.parametrize("state", list(TaskState))
def test_a_state_returns_only_over_a_published_edge(state):
    back = reevaluation(state)
    assert back == EXPECTED[state]
    if back is None or back.state is None:
        # No move: either a new iteration of enriching (retry_wait resumes into it without a
        # self-edge) or no way back at all, which the published machine must agree with.
        if back is None and state not in (S.RECEIVED,):
            with pytest.raises(IllegalTransition):
                transition("task", state, S.ENRICHING)
        if state == S.RETRY_WAIT:
            assert transition("task", state, S.ENRICHING) == S.ENRICHING
        return
    assert transition("task", state, back.state) == S.ENRICHING


def test_the_routed_stages_cover_every_effect_after_assessment():
    action = action_stages(True)
    assert set(ROUTED) <= set(action) and "RUN-05" not in ROUTED
    assert all(action.index(stage) > action.index("RUN-05") for stage in ROUTED)
    # Model call, tool proposal and submission, disposition and delivery are each preceded by a
    # routed stage or are routed themselves; the review stages after delivery are not.
    assert {"RUN-13", "RUN-14", "RUN-15", "RUN-19"} <= set(ROUTED)
    assert not {"RUN-20", "RUN-21"} & set(ROUTED)
    assert RETURNS == {*ROUTED, "RUN-17"} and set(ANALYSIS) >= set(ROUTED) - {
        "RUN-14",
        "RUN-15",
    }
