"""Whether the evidence behind an executed plan was erased, and what a caller sees then (229.36).

A tool's reply may repeat the parameters of its action. They come from the plan, and the plan from
the package of a planning call. Once an item of that package is erased, the reply counts as derived
from the erased evidence. The stored record keeps it, and the broker goes on using it.
"""

from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.model import Execution, Plan, StageCheckpoint
from eaief.ports import SecurityUnit
from eaief.ports.context_storage import context_data

ASSESSMENT, PACKAGE, PROPOSAL = "RUN-05", "RUN-13", "RUN-14"


async def erased_basis(unit: SecurityUnit, plan: Ref) -> bool:
    """An item of the package this plan was proposed from is erased.

    The run's checkpoints name the plan and the package, so this also holds for records of an
    earlier version. A plan that no planning stage proposed has no package.
    """
    stages = await unit.idempotency("workflow.stage")
    points = await unit.repository(StageCheckpoint)
    task = (await (await unit.repository(Plan)).get(plan)).task
    run = await (await unit.idempotency("workflow.task")).lookup(task.id)
    if run is None:
        return False

    async def outputs(stage: str, iteration: int) -> tuple[Ref, ...] | None:
        entry = await stages.lookup(digest([run.result.id, stage, iteration]))
        if entry is None:
            return None
        return tuple(target for target, _ in (await points.get(entry.result)).outputs)

    iteration = 0
    # Every iteration of a run starts with its assessment; one that blocked has no proposal.
    while await outputs(ASSESSMENT, iteration) is not None:
        if plan in (await outputs(PROPOSAL, iteration) or ()):
            package = (await outputs(PACKAGE, iteration) or ())[-1]
            return await (await context_data(unit)).erased(package)
        iteration += 1
    return False


def withheld(row: Execution) -> Execution:
    """The record without the tool's reply. It keeps the stored revision's digest, which no longer
    matches what is left: a reader can tell that something is held back."""
    fields = {name: getattr(row, name) for name in type(row).model_fields}
    return Execution.model_construct(**fields | {"output": None})
