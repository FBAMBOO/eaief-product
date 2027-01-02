"""Host capabilities supplied to a workflow adapter, separate from untrusted signal data."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Literal, Protocol

from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import HumanStep, Lease, ModeDecision, PolicyDecision, Task, TaskState, WorkflowRun
from eaief.model.tasks import TaskOutcome

from .storage import SecurityStore, SecurityUnit


@dataclass(frozen=True)
class Settlement:
    """Transaction-local evidence for cancellation, or a reference to outstanding work."""

    pending: Ref | None = None
    proof: tuple[tuple[Ref, str], ...] = ()


class Access(Protocol):
    """Require a policy decision and a current identity binding for each transaction."""

    @property
    def store(self) -> SecurityStore: ...

    @property
    def clock(self) -> Clock: ...

    @property
    def ids(self) -> IdGenerator: ...

    @property
    def coordinators(self) -> tuple[RequestContext, ...]: ...

    def open(
        self, ctx: RequestContext, action: str, target: Ref, *, write: bool
    ) -> AbstractAsyncContextManager[tuple[SecurityUnit, PolicyDecision]]: ...

    async def requester(
        self, run: Ref, lease: Lease, expected: WorkflowRun, key: str
    ) -> RequestContext: ...

    async def foreign(self, unit: SecurityUnit, run: WorkflowRun, task: Task) -> Settlement: ...

    async def record(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        decision: PolicyDecision,
        refs: tuple[Ref, ...],
        proof: tuple[tuple[Ref, str], ...] = (),
    ) -> None: ...


@dataclass(frozen=True)
class Step:
    """The fenced cursor passed to store-only work. External effects need a separate intent."""

    unit: SecurityUnit
    context: RequestContext
    task: Task
    run: WorkflowRun
    fence: int


@dataclass(frozen=True)
class Advance:
    """Publish the result of this step and optionally park before the following one.

    A replan returns to a configured earlier stage from enriching. Only a declared
    settlement stage may instead return VALIDATING with replan and one compensated dispatch
    reference and digest from reconciling. Verify that evidence under the
    fence and commit both edges through validating to enriching, their events,
    the audit and one checkpoint atomically. Neither edge carries a reason.
    """

    state: TaskState | None = None
    outputs: tuple[tuple[Ref, str], ...] = ()
    events: tuple[Ref, ...] = ()
    wait_seconds: int | None = None
    outcome: TaskOutcome | None = None
    reason: Literal["unassessed"] | None = None
    human: HumanStep | None = None
    delivery: Ref | None = None
    review: Ref | None = None
    specification: Ref | None = None
    mode: ModeDecision | None = None
    replan: bool = False


@dataclass(frozen=True)
class Invocation:
    """Short-lived service work outside the checkpoint transaction."""

    context: RequestContext
    task: Task
    run: WorkflowRun
    lease: Lease
    iteration: int


Publish = Callable[[Step], Awaitable[Advance]]
Prepare = Callable[[Invocation], Awaitable[Publish]]


@dataclass(frozen=True)
class Stage:
    """A versioned slot in a pipeline. Only an explicitly named wake signal is accepted."""

    name: str
    version: str
    apply: Callable[[Step], Awaitable[Advance]]
    signal: str | None = None
    iteration: int = 0
    prepare: Prepare | None = None
    after_answer: int | None = None
    resume_question: bool = False
    # Name the immediately preceding prepared dispatch whose execution this stage settles.
    settles: str | None = None
    # Name the earlier prepared proposal whose last output identifies this round's action.
    # A settlement needs both names. Ordinary stages declare neither.
    proposal: str | None = None


Barrier = Callable[[str, Ref], None]
