"""Host capabilities supplied to a workflow adapter, separate from untrusted signal data."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Literal, Protocol

from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import Lease, PolicyDecision, Task, TaskState, WorkflowRun

from .storage import SecurityStore, SecurityUnit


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

    async def record(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        decision: PolicyDecision,
        refs: tuple[Ref, ...],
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
    """Publish the result of this step and optionally park before the following one."""

    state: TaskState | None = None
    outputs: tuple[tuple[Ref, str], ...] = ()
    events: tuple[Ref, ...] = ()
    wait_seconds: int | None = None
    outcome: (
        Literal[
            "released",
            "conditional",
            "qualified",
            "withheld",
            "released_by_review",
            "withheld_by_review",
            "review_expired",
            "ungated",
        ]
        | None
    ) = None


@dataclass(frozen=True)
class Stage:
    """A versioned slot in a pipeline. Only an explicitly named wake signal is accepted."""

    name: str
    version: str
    apply: Callable[[Step], Awaitable[Advance]]
    signal: str | None = None
    iteration: int = 0


Barrier = Callable[[str, Ref], None]
