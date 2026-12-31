"""Whether the evidence behind an executed plan was erased, and what a caller sees then (229.36).

A tool's reply may repeat the parameters of its action. They come from the plan, and the plan from
the package of a planning call. Once an item of that package is erased, the reply counts as derived
from the erased evidence. The stored record keeps it, and the broker goes on using it.
"""

from eaief.kernel.refs import Ref
from eaief.model import Execution, Plan, StageCheckpoint
from eaief.ports import SecurityUnit
from eaief.ports.context_storage import context_data
from eaief.ports.workflow_storage import workflow_data

PACKAGE, PROPOSAL = "RUN-13", "RUN-14"


async def erased_basis(unit: SecurityUnit, plan: Ref) -> bool:
    """An item of the package this plan was proposed from is erased.

    The run's stored steps name the plan and, in the same iteration, the package, so this also
    holds for records of an earlier version. The numbers of the iterations jump when a task is
    resumed, replanned or re-evaluated, so the steps are read and not counted (314.3). A plan that
    no planning stage proposed has no package.
    """
    task = (await (await unit.repository(Plan)).get(plan)).task
    run = await (await unit.idempotency("workflow.task")).lookup(task.id)
    if run is None:
        return False
    data = await workflow_data(unit)
    points = await unit.repository(StageCheckpoint)

    async def steps(stage: str) -> list[StageCheckpoint]:
        return [await points.get(key) for key in await data.steps(run.result, stage)]

    for proposal in await steps(PROPOSAL):
        if plan not in [target for target, _ in proposal.outputs]:
            continue
        packages = [
            step.outputs[-1][0]
            for step in await steps(PACKAGE)
            if step.iteration == proposal.iteration
        ]
        return await (await context_data(unit)).erased(packages[-1])
    return False


def withheld(row: Execution) -> Execution:
    """The record without the tool's reply. It keeps the stored revision's digest, so it no longer
    parses again as an execution. Nothing in it marks the reply as withheld (309.3, #132)."""
    fields = {name: getattr(row, name) for name in type(row).model_fields}
    return Execution.model_construct(**fields | {"output": None})
