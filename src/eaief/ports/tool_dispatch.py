"""One-call, broker-issued authority for installed Tool implementations."""

from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, Protocol, TypeVar, final, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import EAIEFError, OperationTimeout
from eaief.kernel.refs import Ref
from eaief.kernel.secrets import SecretStr
from eaief.model import ActionIntent, Execution, JsonObject, Receipt
from eaief.model.base import Digest, Instant

from .adapters import Tool

ToolMethod = Literal["submit", "status", "readback", "cancel", "compensate"]
ToolPhase = Literal["submit", "replay", "status", "readback", "cancel", "compensate"]
R = TypeVar("R", Execution, Receipt)


class ToolAuthorityError(EAIEFError):
    """The adapter has no current authority for this call."""

    code = "tool-authority"
    title = "No current tool authority"

    def __init__(self) -> None:
        super().__init__(self.title)


class ToolFenceMismatch(ToolAuthorityError):
    code = "tool-fence-mismatch"
    title = "The tool fence is stale or mismatched"


class ToolDeadlineExceeded(OperationTimeout):
    code = "tool-deadline"
    title = "The tool call deadline has passed"

    def __init__(self) -> None:
        super().__init__(self.title)


class ToolUnsupported(EAIEFError):
    code = "tool-unsupported"
    title = "The installed tool does not support this operation"

    def __init__(self) -> None:
        super().__init__(self.title)


class ToolOutcomeUnknown(EAIEFError):
    code = "tool-outcome-unknown"
    title = "The external outcome is uncertain"

    def __init__(self) -> None:
        super().__init__(self.title)


class ToolObservationUnavailable(EAIEFError):
    code = "tool-observation-unavailable"
    title = "The tool observation is unavailable"

    def __init__(self) -> None:
        super().__init__(self.title)


class ToolTargetRefused(EAIEFError):
    code = "tool-target-refused"
    title = "The external system refused the operation"

    def __init__(self, evidence: JsonObject) -> None:
        super().__init__(self.title)
        self.evidence = evidence


@final
class ToolGrant:
    """An identity handle. An instance alone confers no authority."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class ToolHandoff:
    phase: ToolPhase
    execution: Execution
    intent: ActionIntent
    action_digest: Digest
    idempotency_key: str
    fence: int
    deadline: Instant
    credentials: Mapping[str, SecretStr] = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "credentials", MappingProxyType(dict(self.credentials)))


@runtime_checkable
class BindableTool(Tool, Protocol):
    def bind(self, grant: ToolGrant, /) -> Tool: ...


class DispatchGate(Protocol):
    def open(
        self,
        grant: ToolGrant,
        context: RequestContext,
        method: ToolMethod,
        execution: Ref | None,
        intent: ActionIntent | None,
        fence: int | None,
    ) -> AbstractAsyncContextManager[ToolHandoff]: ...


# Each task inherits the calling broker's gate. A grant from another broker
# cannot select that broker's gate, even when both brokers share an event loop.
_gate: ContextVar[DispatchGate | None] = ContextVar("eaief_tool_gate", default=None)


@contextmanager
def _dispatch_scope(gate: DispatchGate) -> Iterator[None]:
    """Enter the issuing broker's gate for the duration of one adapter invocation."""
    marker = _gate.set(gate)
    try:
        yield
    finally:
        _gate.reset(marker)


async def handoff(
    grant: ToolGrant | None,
    context: RequestContext,
    method: ToolMethod,
    /,
    *,
    execution: Ref | None = None,
    intent: ActionIntent | None = None,
    fence: int | None = None,
    transfer: Callable[[ToolHandoff], Awaitable[R]],
) -> R:
    """Redeem the grant once, holding the issuing broker's claim through transfer."""
    gate = _gate.get()
    if grant is None or gate is None:
        raise ToolAuthorityError()
    async with gate.open(grant, context, method, execution, intent, fence) as payload:
        try:
            return await transfer(payload)
        except (
            ToolAuthorityError,
            ToolDeadlineExceeded,
            ToolObservationUnavailable,
            ToolOutcomeUnknown,
            ToolTargetRefused,
            ToolUnsupported,
        ):
            raise
        except Exception:
            pass
        # Raise outside the handler so transport text does not survive in __context__.
        raise ToolOutcomeUnknown()


@final
class DiscoveryGrant:
    """A distinct identity handle, accepted only by the active metadata gate."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class DiscoveryHandoff:
    """Give one listing the deadline and an immutable mapping of read credentials."""

    deadline: Instant
    credentials: Mapping[str, SecretStr] = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "credentials", MappingProxyType(dict(self.credentials)))


@dataclass(frozen=True, slots=True)
class Listing:
    """One complete bounded listing, or a fixed refusal without server text."""

    outcome: Literal["found", "absent", "oversize", "pagination", "ambiguous"]
    schemas: JsonObject | None = None


@runtime_checkable
class Discoverable(Protocol):
    """Offer optional schema discovery under a separate broker-issued grant."""

    async def discover(self, context: RequestContext, grant: DiscoveryGrant | None) -> Listing: ...


class DiscoveryGate(Protocol):
    """Redeem only the active read grant or raise ToolAuthorityError."""

    def redeem(self, grant: DiscoveryGrant, context: RequestContext) -> DiscoveryHandoff: ...


_discovery: ContextVar[DiscoveryGate | None] = ContextVar("eaief_discovery", default=None)


@contextmanager
def _discovery_scope(gate: DiscoveryGate) -> Iterator[None]:
    token = _discovery.set(gate)
    try:
        yield
    finally:
        _discovery.reset(token)


async def discover_with(
    grant: DiscoveryGrant | None,
    context: RequestContext,
    transfer: Callable[[DiscoveryHandoff], Awaitable[Listing]],
) -> Listing:
    """Redeem read authority once and translate transport errors to unavailable observations."""
    gate = _discovery.get()
    if gate is None or grant is None:
        raise ToolAuthorityError()
    payload = gate.redeem(grant, context)
    try:
        return await transfer(payload)
    except Exception:
        pass
    raise ToolObservationUnavailable()
