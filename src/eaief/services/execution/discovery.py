"""Authorise a read of one remote schema without disclosing the action."""

from collections.abc import Mapping
from datetime import datetime

import anyio
from pydantic import JsonValue, SecretStr

from eaief.kernel.canonical import digest
from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.model import Capability, JsonObject
from eaief.ports.tool_dispatch import (
    Discoverable,
    DiscoveryGrant,
    DiscoveryHandoff,
    ToolAuthorityError,
    _discovery_scope,
)


class DiscoveryFailure(Exception):
    """Internal flow control. Every broker phase translates this to a durable observation."""

    def __init__(self, outcome: str, detail: JsonObject) -> None:
        super().__init__()
        self.outcome = outcome
        self.detail = detail


class SchemaGate:
    """Authorise one schema read within the remaining lease and route deadline."""

    def __init__(
        self,
        clock: Clock,
        ctx: RequestContext,
        deadline: datetime,
        credentials: Mapping[str, SecretStr],
    ) -> None:
        self.clock, self.ctx = clock, ctx
        self.payload = DiscoveryHandoff(deadline, credentials)
        self.grant = DiscoveryGrant()
        self.spent = False
        self.owner: int | None = None

    def redeem(self, grant: DiscoveryGrant, context: RequestContext) -> DiscoveryHandoff:
        """Reject a foreign, expired or spent grant before disclosing read credentials."""
        if (
            grant is not self.grant
            or self.spent
            or self.owner != anyio.get_current_task().id
            or context != self.ctx
            or self.clock.now() >= self.payload.deadline
        ):
            raise ToolAuthorityError()
        self.spent = True
        return self.payload

    async def check(self, tool: Discoverable, cap: Capability) -> JsonObject:
        """Return comparison digests on a match or raise a redacted discovery failure."""
        expected = digest(
            {"input": cap.input_schema.unpack(), "output": cap.output_schema.unpack()}
        )
        observed = None
        reason = "unavailable"
        remaining = (self.payload.deadline - self.clock.now()).total_seconds()
        self.owner = anyio.get_current_task().id
        try:
            with anyio.move_on_after(max(remaining, 0)) as bound, _discovery_scope(self):
                if remaining > 0:
                    answer = await tool.discover(self.ctx, self.grant)
                    if not self.spent:
                        raise ToolAuthorityError()
                    if answer.outcome == "found" and answer.schemas is not None:
                        observed = digest(answer.schemas.unpack())
                        reason = "matched" if observed == expected else "mismatch"
                    elif answer.outcome in ("absent", "oversize", "pagination", "ambiguous"):
                        reason = answer.outcome
        except Exception:
            reason = "unavailable"
        finally:
            self.owner = None
        if (
            bound.cancel_called
            or anyio.current_time() >= bound.deadline
            or self.clock.now() >= self.payload.deadline
        ):
            reason = "late"
        info: dict[str, JsonValue] = {
            "matched": reason == "matched",
            "reason": reason,
            "expected": expected,
            "observed": observed,
        }
        detail = JsonObject({"discovery": info})
        if reason != "matched":
            raise DiscoveryFailure(reason, detail)
        return detail
