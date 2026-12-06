"""Authorize each external token count and reserve its declared budget dimensions."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import BudgetObservation, BudgetQuantity, JsonObject, ModelRequest, TokenUsage
from eaief.model.budget import Dimension
from eaief.services.budget import BudgetLedger, CallBudget

CountTokens = Callable[[RequestContext, ModelRequest], Awaitable[TokenUsage]]


@dataclass(frozen=True)
class RemoteCount:
    count_tokens: CountTokens
    ledger: BudgetLedger
    consumes: frozenset[Dimension]
    bounds: Callable[[RequestContext, Ref, str, ModelRequest], CallBudget] | None = None

    def for_build(self, task: Ref, stage: str, resource: Ref, epoch: str) -> CountTokens:
        position = 0

        async def count(ctx: RequestContext, request: ModelRequest) -> TokenUsage:
            nonlocal position
            child = replace(
                ctx, request_id=digest([ctx.request_id, "context.token-count", position])
            )
            position += 1

            async def send() -> TokenUsage:
                permit = await self.ledger.policy.enforce(
                    child,
                    "egress.model",
                    resource,
                    attributes=JsonObject({"classification": request.classification}),
                )
                if (
                    permit.effect != "permit"
                    or permit.obligations
                    or permit.resource != resource
                    or permit.policy_epoch != epoch
                ):
                    raise PolicyDenied("Token count has no current egress decision.")
                return await self.count_tokens(child, request)

            if not self.consumes:
                return await send()
            if self.bounds is None:
                raise ConfigurationError(
                    "Declare the bounds for the configured token-count operation."
                )
            plan = self.bounds(child, task, stage, request)
            if plan.task != task or plan.stage != stage:
                raise ConfigurationError("Token-count bounds must cover this task and stage.")

            def observed(_: TokenUsage, upper: BudgetQuantity) -> BudgetObservation:
                if upper.dimension == "calls":
                    return BudgetObservation(
                        basis="actual",
                        quantity=BudgetQuantity(dimension="calls", unit="calls", value=1),
                    )
                return BudgetObservation(basis="unknown")

            return await self.ledger.call(
                child,
                task,
                stage,
                plan.bounds,
                plan.expires_at,
                send,
                observed,
                consumes=self.consumes,
            )

        return count
