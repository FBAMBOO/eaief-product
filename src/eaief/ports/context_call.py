"""A model adapter redeems a stored context input at its configured destination."""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, ModelChunk
from eaief.model.context import StrategyVersion
from eaief.model.verification import CitationQuestion

from .storage import UnitOfWork

ContextBudgetAdmission = Callable[[UnitOfWork], Awaitable[None]]


@dataclass(frozen=True)
class PreparedContext:
    text: str
    classification: str
    format: StrategyVersion
    verify: Callable[[UnitOfWork], Awaitable[None]]
    output_schema: JsonObject | None = None


class ContextInputReader(Protocol):
    async def prepare_context(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        adapter: Ref,
        package: Ref,
        resource: Ref,
        model: str,
    ) -> PreparedContext: ...


class ContextProvider(Protocol):
    async def complete_context(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        adapter: Ref,
        package: Ref,
        *,
        stream: bool = False,
        reserve_budget: ContextBudgetAdmission | None = None,
    ) -> ModelChunk | AsyncIterator[ModelChunk]: ...


@runtime_checkable
class CitationInputReader(Protocol):
    async def prepare_citation(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        adapter: Ref,
        package: Ref,
        resource: Ref,
        model: str,
        question: CitationQuestion,
    ) -> PreparedContext: ...


class CitationProvider(Protocol):
    async def complete_citation(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        adapter: Ref,
        package: Ref,
        question: CitationQuestion,
        *,
        reserve_budget: ContextBudgetAdmission,
    ) -> ModelChunk: ...
