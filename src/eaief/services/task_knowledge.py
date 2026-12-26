"""Open tasks that used a stopped knowledge item are re-evaluated first (229.31).

A stop issues its notice in the transaction that changes the item, with one pending effect for
each task that used the item (the use recorded the task as a dependant). While an effect is
pending on a task:

- the task's model reservation, tool submission, delivery and review release each refuse inside
  their own transaction, so a stop committed after a stage started still holds back its effect;
- the next stage that could lead to one of those effects returns the task to RUN-05 on a new
  iteration, over published task edges only, and the new iteration runs RUN-08, RUN-11 and a
  fresh projection without resolving the old iteration's checkpoints;
- RUN-05 closes the effects issued before it started, in the transaction that publishes it. A
  notice issued while it runs stays pending and returns the task again.

States (174.7 stands, no new state or edge):

- `enriching` and `retry_wait` start a new iteration without a self-edge;
- `scoped`, `waiting_human`, `blocked`, `planning`, `awaiting_approval` and `validating` take
  their published edge to `enriching`. A scoped task reaches RUN-05 on its own path; a waiting
  or blocked task only runs again through its answer, expiry or resume, and those return to RUN-05
  or stay blocked;
- `executing` has no edge to `enriching`: the submission refuses before the broker queues
  anything, the stage records the refusal as `validating`, and the disposition stage returns the
  task from there. A dispatched action is settled first and never submitted again by the engine;
- `reconciling` settles first and is returned from `validating`;
- `cancel_requested` finishes its cancellation; nothing returns it;
- `received` has run no stage that can use knowledge;
- `completed`, `partial`, `failed`, `cancelled` and `archived` are never reopened. The notice pass
  closes their effects.
"""

from eaief.kernel.errors import MissingRecord, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import KnowledgeItem, KnowledgeState, TaskState
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.storage import SecurityUnit
from eaief.ports.workflow import Advance

OUTSTANDING = "A knowledge notice against this task is outstanding."
UNSUPPORTED = "Knowledge this task relied on rests on an item that is stopped or lost."
ITERATE = frozenset({TaskState.ENRICHING, TaskState.RETRY_WAIT})
REENTER = frozenset(
    {
        TaskState.SCOPED,
        TaskState.WAITING_HUMAN,
        TaskState.BLOCKED,
        TaskState.PLANNING,
        TaskState.AWAITING_APPROVAL,
        TaskState.VALIDATING,
    }
)
FINAL = frozenset(
    {
        TaskState.COMPLETED,
        TaskState.PARTIAL,
        TaskState.FAILED,
        TaskState.CANCELLED,
        TaskState.ARCHIVED,
    }
)
# Stages after RUN-05 whose work can lead to a model call, a tool call or a delivery. RUN-16
# submits under the broker's refusal and RUN-17 returns a refused submission; RUN-20 and RUN-21
# follow a delivery that already exists and hold its review release instead.
ROUTED = ("RUN-08", "RUN-11", "RUN-12", "RUN-13", "RUN-14", "RUN-15", "RUN-18", "RUN-19")


def reevaluation(state: TaskState) -> Advance | None:
    """The published way back to RUN-05 from this state, or None when there is none."""
    if state in ITERATE:
        return Advance(replan=True)
    if state in REENTER:
        return Advance(TaskState.ENRICHING, replan=True)
    return None


async def outstanding(unit: SecurityUnit, task: Ref) -> bool:
    return await (await knowledge_data(unit)).outstanding(task)


async def require_current(unit: SecurityUnit, task: Ref) -> None:
    """Refuse an effect of a task while a knowledge notice against it is pending.

    Each active item the task relied on is checked as a use is (245.4.5): a stop or a loss of
    footing anywhere below it holds the effect from that commit, before the pass reaches the item
    and notifies the task. An item already stopped is skipped: its own notice reached the task.
    So is an item whose lost support was told to the task at the loss: no notice is outstanding,
    so the task was re-evaluated after it, and no later use of the item was admitted.
    """
    from eaief.services.knowledge.footing import told
    from eaief.services.knowledge.use import standing

    if await outstanding(unit, task):
        raise StorageConflict(OUTSTANDING)
    repo = await unit.repository(KnowledgeItem)
    for key in await (await knowledge_data(unit)).relied("task", task.id):
        latest = (await repo.history(key.id))[-1]
        if latest.state != KnowledgeState.ACTIVE or task.id in {
            t.id for t in await told(unit, latest)
        }:
            continue
        try:
            await standing(unit, Ref(key.kind, key.id, latest.revision, key.tenant))
        except MissingRecord:
            raise StorageConflict(UNSUPPORTED) from None
