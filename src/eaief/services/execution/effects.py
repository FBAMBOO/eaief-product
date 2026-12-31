"""What the earlier actions of a task left behind (#114, 262.2).

The broker recognises a repeat only within one intent. A task that plans again asks here whether
an action of an earlier plan still has its effect.
"""

from dataclasses import dataclass

from eaief.kernel.errors import StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import Execution, Receipt
from eaief.model.base import Digest
from eaief.model.state_machines import ExecutionState as State
from eaief.ports.action_storage import ActionData, action_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.storage import SecurityUnit

from .journal import current_execution, execution_ref

ABSENT = frozenset({State.COMPENSATED, State.CANCELLED_BEFORE_SUBMIT, State.FAILED_PRE_SUBMIT})


@dataclass(frozen=True)
class Effect:
    """An execution whose effect is in place, or not settled either way."""

    execution: Ref
    digest: Digest
    settled: bool

    @property
    def name(self) -> str:
        return f"{self.execution.id}@{self.execution.revision}"

    @property
    def evidence(self) -> tuple[Ref, str]:
        return self.execution, self.digest


async def standing_effects(unit: SecurityUnit, task: Ref, key: str) -> tuple[Effect, ...]:
    """The effects of the task's executions in plan order, without the execution of ``key``.

    An execution that was compensated, cancelled before submission or failed before submission has
    no effect in place and is left out. Every other one counts.
    """
    data = await action_data(unit)
    edges = await knowledge_data(unit)
    head = await data.latest("plan", task.id)
    found: list[Effect] = []
    for revision in range(1, head.sequence + 1 if head else 1):
        plan = await data.get("plan", task.id, revision)
        if plan is None:
            raise StorageIntegrity("A plan revision of the task is missing.")
        executions = {
            child.id: child
            for child in await edges.dependants(plan.target)
            if child.kind == "execution"
        }
        for _, target in sorted(executions.items()):
            row = await current_execution(unit, target)
            if row.compensates is not None or row.idempotency_key == key:
                continue
            effect = await _effect(unit, data, row)
            if effect is not None:
                found.append(effect)
    return tuple(found)


async def _effect(unit: SecurityUnit, data: ActionData, row: Execution) -> Effect | None:
    if row.state in ABSENT:
        return None
    settled = row.state == State.VERIFIED
    if settled:
        # A verified action keeps its state when it is reversed; its compensation says so.
        link = await data.latest("execution-compensation", row.id)
        if link is not None:
            child = await current_execution(unit, link.target)
            if child.state == State.VERIFIED:
                proof = await data.latest("execution-receipt", child.id)
                if proof is not None:
                    receipt = await (await unit.repository(Receipt)).get(proof.target)
                    if receipt.execution.id == child.id and receipt.comparison == "match":
                        return None
                settled = False
            else:
                settled = child.state in (State.CANCELLED_BEFORE_SUBMIT, State.FAILED_PRE_SUBMIT)
        elif await data.get("compensation-manual", row.id, 1) is not None:
            settled = False
    return Effect(execution_ref(row), row.digest, settled)
