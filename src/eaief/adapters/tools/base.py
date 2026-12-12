"""Fixed, operator-installed transports. All five operations redeem broker grants."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Self

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.refs import Ref
from eaief.model import ActionIntent, Capability, Execution, Receipt
from eaief.model.state_machines import ExecutionState
from eaief.ports.tool_dispatch import (
    ToolGrant,
    ToolHandoff,
    ToolObservationUnavailable,
    ToolOutcomeUnknown,
    ToolUnsupported,
    handoff,
)

Exchange = Callable[[ToolHandoff], Awaitable[JsonValue]]


def operation(hand: ToolHandoff) -> str:
    """Select the configured operation, using the original submit route for replay."""
    return "submit" if hand.phase == "replay" else hand.phase


def arguments(hand: ToolHandoff) -> dict[str, JsonValue]:
    """Encode only the fields permitted for this phase, excluding all credentials."""
    return {
        "execution": hand.execution.id,
        "revision": hand.execution.revision,
        "key": hand.idempotency_key,
        "fence": hand.fence,
        "parameters": hand.intent.parameters.unpack()
        if operation(hand) in ("submit", "compensate")
        else {},
    }


@dataclass(frozen=True, kw_only=True)
class BoundTool:
    """Redeem one broker grant per operation and reject invalid or uncertain replies."""

    descriptor: Capability
    grant: ToolGrant | None = field(default=None, repr=False)

    def bind(self, grant: ToolGrant, /) -> Self:
        """Return a new invocation bound to a grant that the broker still has to verify."""
        return replace(self, grant=grant)

    async def describe(self, context: RequestContext) -> Capability:
        """Return the installed descriptor without opening a connection or using a grant."""
        return self.descriptor

    def check_operations(self, configured: Mapping[str, object]) -> None:
        """Reject configuration that omits a declared operation or adds an undeclared one."""
        if set(configured) != {"submit", *(self.descriptor.supported_operations or ())}:
            raise ConfigurationError("Declare exactly the operations supported by the tool.")

    async def _exchange(self, hand: ToolHandoff) -> JsonValue:
        raise ToolUnsupported()

    async def _invoke(self, hand: ToolHandoff) -> JsonValue:
        if operation(hand) not in {"submit", *(self.descriptor.supported_operations or ())}:
            raise ToolUnsupported()
        value = await self._exchange(hand)
        if value is None:
            if hand.phase in ("status", "readback"):
                raise ToolObservationUnavailable()
            raise ToolOutcomeUnknown()
        # Never echo credentials even when a target returns them in the body.
        from json import dumps

        body = dumps(value, ensure_ascii=False)
        if any(
            dumps(v.get_secret_value(), ensure_ascii=False)[1:-1] in body
            for v in hand.credentials.values()
        ):
            raise ToolOutcomeUnknown()
        return value

    async def _report(self, hand: ToolHandoff) -> Execution:
        value = await self._invoke(hand)
        report = hand.execution.model_dump(mode="json", exclude={"digest"})
        report.update(state=ExecutionState.BUSINESS_COMPLETED.value, output={"value": value})
        return Execution.model_validate_json(canonical_json(report))

    async def _receipt(self, hand: ToolHandoff) -> Receipt:
        value = await self._invoke(hand)
        receipt = Receipt.model_validate_json(canonical_json(value))
        row = hand.execution
        if not receipt.evidence or receipt.execution != Ref(
            "execution", row.id, row.revision, row.tenant
        ):
            raise ToolObservationUnavailable()
        return receipt

    async def submit(self, context: RequestContext, intent: ActionIntent, fence: int) -> Execution:
        """Submit once through the active gate or raise a typed dispatch error."""
        return await handoff(
            self.grant, context, "submit", intent=intent, fence=fence, transfer=self._report
        )

    async def status(self, context: RequestContext, execution: Ref) -> Execution:
        """Report current status or signal an unavailable or uncertain observation."""
        return await handoff(
            self.grant, context, "status", execution=execution, transfer=self._report
        )

    async def readback(self, context: RequestContext, execution: Ref) -> Receipt:
        """Require evidence for the authorised revision or signal an unavailable observation."""
        return await handoff(
            self.grant, context, "readback", execution=execution, transfer=self._receipt
        )

    async def cancel(self, context: RequestContext, execution: Ref) -> Execution:
        """Request cancellation through the gate or reject an unsupported operation."""
        return await handoff(
            self.grant, context, "cancel", execution=execution, transfer=self._report
        )

    async def compensate(
        self, context: RequestContext, execution: Ref, intent: ActionIntent
    ) -> Execution:
        """Invoke an authorised correction or reject an unsupported operation."""
        return await handoff(
            self.grant,
            context,
            "compensate",
            execution=execution,
            intent=intent,
            transfer=self._report,
        )


@dataclass(frozen=True, kw_only=True)
class PythonTool(BoundTool):
    """Call installed async operations and reject missing or non-callable entries."""

    operations: Mapping[str, Exchange]

    def __post_init__(self) -> None:
        self.check_operations(self.operations)
        if not all(callable(item) for item in self.operations.values()):
            raise ConfigurationError("Register async callables at installation.")
        object.__setattr__(self, "operations", MappingProxyType(dict(self.operations)))

    async def _exchange(self, hand: ToolHandoff) -> JsonValue:
        return await self.operations[operation(hand)](hand)
