"""Budgeted adapter entry points used by task specification and enrichment."""

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import (
    BudgetObservation,
    BudgetQuantity,
    ModelCallDetails,
    ModelChunk,
    ModelObservation,
    RetrievalPlan,
    RetrievalResult,
    TokenUsage,
)
from eaief.model.base import Value
from eaief.model.budget import Basis, Dimension
from eaief.model.verification import CitationQuestion
from eaief.ports import Embedder, ModelProvider
from eaief.ports.context_call import CitationProvider, ContextBudgetAdmission, ContextProvider

from .ledger import BudgetLedger


@runtime_checkable
class ObservationReader(Protocol):
    async def readback(self, context: RequestContext, observation_id: str) -> ModelObservation: ...


def measured_usage(details: ModelCallDetails | None, upper: BudgetQuantity) -> BudgetObservation:
    """Convert a WP-08 observation into the caller's dimension without inventing a measurement."""
    if details is not None:
        if upper.dimension == "cost" and details.cost.amount is not None and details.cost.currency:
            return BudgetObservation(
                basis=details.cost.basis,
                quantity=BudgetQuantity(
                    dimension="cost",
                    unit=details.cost.currency,
                    value=format(details.cost.amount, "f"),
                ),
            )
        if upper.dimension == "calls" and details.attempts:
            return BudgetObservation(
                basis="actual",
                quantity=BudgetQuantity(
                    dimension="calls", unit="calls", value=len(details.attempts)
                ),
            )
        if upper.dimension == "tokens":
            usages: tuple[TokenUsage, ...]
            if details.total_tokens is not None:
                usages = (details.total_tokens,)
            else:
                usages = (details.prompt_tokens, details.completion_tokens)
            if all(u.count is not None for u in usages):
                basis: Basis = (
                    "estimated" if any(u.basis == "estimated" for u in usages) else "actual"
                )
                return BudgetObservation(
                    basis=basis,
                    quantity=BudgetQuantity(
                        dimension="tokens",
                        unit="tokens",
                        value=sum(u.count for u in usages if u.count is not None),
                    ),
                )
    return BudgetObservation(basis="unknown")


class PlanExecutor(Protocol):
    async def execute(
        self, ctx: RequestContext, plan: RetrievalPlan
    ) -> tuple[RetrievalResult, ...]: ...


@dataclass(frozen=True)
class CallBudget:
    """A caller-supplied upper bound for every consumed dimension of one logical operation."""

    task: Ref
    stage: str
    bounds: tuple[BudgetQuantity, ...]
    expires_at: datetime


@dataclass(frozen=True)
class DirectTaskModel:
    """The configured provider, destination and classification for direct task calls."""

    provider: ModelProvider
    destination: Ref
    name: str
    classification: str


CallKind = Literal["completion", "embedding", "retrieval"]


class BudgetedCalls:
    """Enter the model, embedding or retrieval port only after durable admission."""

    def __init__(
        self, ledger: BudgetLedger, dimensions: Mapping[CallKind, frozenset[Dimension]]
    ) -> None:
        self.ledger = ledger
        self._dimensions = {kind: frozenset(values) for kind, values in dimensions.items()}

    def _consumes(self, kind: CallKind) -> frozenset[Dimension]:
        required = self._dimensions.get(kind)
        if not required:
            raise ConfigurationError("Declare the consumed budget dimensions for this operation.")
        return required

    async def complete(
        self,
        ctx: RequestContext,
        budget: CallBudget,
        target: DirectTaskModel,
        source: Ref,
        observed: Callable[[tuple[ModelChunk, ...], BudgetQuantity], BudgetObservation]
        | None = None,
        *,
        stream: bool = False,
        proposal: type[Value] | None = None,
    ) -> tuple[ModelChunk, ...]:
        """Redeem the caller's stored task input, then hold its budget across all chunks."""
        from eaief.services.requirements.task_inputs import direct_request

        if not isinstance(source, Ref):
            raise InvalidValue("A direct task completion requires a stored input reference.")
        request = await direct_request(
            self.ledger.policy, ctx, budget.task, source, target, stream=stream, proposal=proposal
        )
        return await self._charge_completion(
            ctx, budget, target.provider, lambda _: target.provider.complete(ctx, request), observed
        )

    async def complete_context(
        self,
        ctx: RequestContext,
        budget: CallBudget,
        provider: ContextProvider,
        adapter: Ref,
        package: Ref,
        *,
        stream: bool = False,
    ) -> tuple[ModelChunk, ...]:
        return await self._charge_completion(
            ctx,
            budget,
            provider,
            lambda admit: provider.complete_context(
                ctx,
                budget.task,
                budget.stage,
                adapter,
                package,
                stream=stream,
                reserve_budget=admit,
            ),
            None,
            context_backed=True,
        )

    async def complete_citation(
        self,
        ctx: RequestContext,
        budget: CallBudget,
        provider: CitationProvider,
        adapter: Ref,
        package: Ref,
        question: CitationQuestion,
    ) -> ModelChunk:
        async def start(admit: ContextBudgetAdmission | None) -> ModelChunk:
            if admit is None:
                raise ConfigurationError(
                    "Citation verification requires a transactional budget reservation."
                )
            return await provider.complete_citation(
                ctx, budget.task, budget.stage, adapter, package, question, reserve_budget=admit
            )

        chunks = await self._charge_completion(
            ctx, budget, provider, start, None, context_backed=True
        )
        return chunks[-1]

    async def _charge_completion(
        self,
        ctx: RequestContext,
        budget: CallBudget,
        provider: object,
        start: Callable[
            [ContextBudgetAdmission | None], Awaitable[ModelChunk | AsyncIterator[ModelChunk]]
        ],
        observed: Callable[[tuple[ModelChunk, ...], BudgetQuantity], BudgetObservation] | None,
        *,
        context_backed: bool = False,
    ) -> tuple[ModelChunk, ...]:
        details: ModelCallDetails | None = None

        async def run(admit: ContextBudgetAdmission | None) -> tuple[ModelChunk, ...]:
            nonlocal details
            result = await start(admit)
            chunks = (
                (result,)
                if isinstance(result, ModelChunk)
                else tuple([chunk async for chunk in result])
            )
            if observed is None and chunks and isinstance(provider, ObservationReader):
                terminal = chunks[-1].observation
                if terminal is not None and terminal.tenant == ctx.tenant:
                    try:
                        journal = await provider.readback(ctx, terminal.id)
                    except PolicyDenied:
                        pass  # The call completed, but its usage is unknown to this caller.
                    else:
                        if (journal.id, journal.tenant, journal.revision) == (
                            terminal.id,
                            terminal.tenant,
                            terminal.revision,
                        ):
                            details = journal.call
            return chunks

        measure = observed or (lambda _, upper: measured_usage(details, upper))
        consumes = self._consumes("completion")
        if context_backed:
            return await self.ledger.context_call(
                ctx,
                budget.task,
                budget.stage,
                budget.bounds,
                budget.expires_at,
                run,
                measure,
                consumes=consumes,
            )
        return await self.ledger.call(
            ctx,
            budget.task,
            budget.stage,
            budget.bounds,
            budget.expires_at,
            lambda: run(None),
            measure,
            consumes=consumes,
        )

    async def embed(
        self,
        ctx: RequestContext,
        budget: CallBudget,
        provider: Embedder,
        texts: tuple[str, ...],
        observed: Callable[[tuple[tuple[float, ...], ...], BudgetQuantity], BudgetObservation],
    ) -> tuple[tuple[float, ...], ...]:
        """Reserve the batch upper bound before entering the embedding port."""
        return await self.ledger.call(
            ctx,
            budget.task,
            budget.stage,
            budget.bounds,
            budget.expires_at,
            lambda: provider.embed(ctx, texts),
            observed,
            consumes=self._consumes("embedding"),
        )

    async def retrieve(
        self,
        ctx: RequestContext,
        budget: CallBudget,
        executor: PlanExecutor,
        plan: RetrievalPlan,
        observed: Callable[[tuple[RetrievalResult, ...], BudgetQuantity], BudgetObservation],
    ) -> tuple[RetrievalResult, ...]:
        """Run a WP-07 plan with its caller's context and exact task scope."""
        if plan.task != budget.task or plan.tenant != ctx.tenant:
            raise InvalidValue("The retrieval plan must belong to the budgeted task.")
        return await self.ledger.call(
            ctx,
            budget.task,
            budget.stage,
            budget.bounds,
            budget.expires_at,
            lambda: executor.execute(ctx, plan),
            observed,
            consumes=self._consumes("retrieval"),
        )
