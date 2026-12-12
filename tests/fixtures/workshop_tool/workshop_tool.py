"""A separately type-checkable installed Tool example with an injected instrument."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model import ActionIntent, Capability, Execution, Receipt
from eaief.ports.adapters import Tool
from eaief.ports.tool_dispatch import BindableTool, ToolGrant, ToolHandoff, handoff


@dataclass(frozen=True)
class WorkshopTool:
    descriptor: Capability
    exchange: Callable[[ToolHandoff], Awaitable[Execution]]
    observe: Callable[[ToolHandoff], Awaitable[Receipt]]
    grant: ToolGrant | None = None

    def bind(self, grant: ToolGrant, /) -> Tool:
        return replace(self, grant=grant)

    async def describe(self, context: RequestContext) -> Capability:
        return self.descriptor

    async def submit(self, context: RequestContext, intent: ActionIntent, fence: int) -> Execution:
        return await handoff(
            self.grant, context, "submit", intent=intent, fence=fence, transfer=self.exchange
        )

    async def cancel(self, context: RequestContext, execution: Ref) -> Execution:
        return await handoff(
            self.grant, context, "cancel", execution=execution, transfer=self.exchange
        )

    async def compensate(
        self, context: RequestContext, execution: Ref, intent: ActionIntent
    ) -> Execution:
        return await handoff(
            self.grant,
            context,
            "compensate",
            execution=execution,
            intent=intent,
            transfer=self.exchange,
        )

    async def status(self, context: RequestContext, execution: Ref) -> Execution:
        return await handoff(
            self.grant, context, "status", execution=execution, transfer=self.exchange
        )

    async def readback(self, context: RequestContext, execution: Ref) -> Receipt:
        return await handoff(
            self.grant, context, "readback", execution=execution, transfer=self.observe
        )


def configured_tool(
    descriptor: Capability,
    exchange: Callable[[ToolHandoff], Awaitable[Execution]],
    observe: Callable[[ToolHandoff], Awaitable[Receipt]],
) -> BindableTool:
    return WorkshopTool(descriptor, exchange, observe)
