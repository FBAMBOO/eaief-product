"""A model adapter redeems a stored context input at its configured destination."""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, ModelChunk
from eaief.model.context import StrategyVersion
from eaief.model.verification import CitationQuestion

from .storage import UnitOfWork

ContextBudgetAdmission = Callable[[UnitOfWork], Awaitable[None]]


@dataclass
class _Booking:
    tenant: str
    principal: str
    holds: tuple[Ref, ...] = ()


_booking: ContextVar[_Booking | None] = ContextVar("model_booking", default=None)


@contextmanager
def model_booking(ctx: RequestContext) -> Iterator[_Booking]:
    """Carry only the current ledger's receipts through direct and nested provider calls."""
    booking = _Booking(ctx.tenant, ctx.principal)
    token = _booking.set(booking)
    try:
        yield booking
    finally:
        # A background child may already have inherited this context.
        booking.holds = ()
        _booking.reset(token)


def booking_evidence(ctx: RequestContext) -> tuple[Ref, ...]:
    """Correlate an observation with a reservation. Never a source of authority."""
    booking = _booking.get()
    if booking is None or (ctx.tenant, ctx.principal) != (booking.tenant, booking.principal):
        return ()
    return booking.holds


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
