"""Fit complete, policy-eligible evidence to the destination's actual framed input."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import cast

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.model import (
    ContextBlock,
    ContextItem,
    JsonObject,
    ModelMessage,
    ModelRequest,
    TokenUsage,
)
from eaief.model.context import ContextBudget, ContextOmission
from eaief.model.information import Classification
from eaief.model.policy import Lattice

from .render import item_frame, render
from .selection import Selection
from .strategies import Strategies

CountTokens = Callable[[RequestContext, ModelRequest], Awaitable[TokenUsage]]


def ceiling_filter(
    items: tuple[ContextItem, ...], allowed: frozenset[str]
) -> tuple[tuple[ContextItem, ...], tuple[ContextOmission, ...]] | ContextItem:
    kept = []
    omissions = []
    for item in items:
        if item.classification in allowed:
            kept.append(item)
        elif item.pinned:
            return item
        else:
            omissions.append(
                ContextOmission(
                    evidence=item.evidence, locator=item.locator, reason="classification"
                )
            )
    return tuple(kept), tuple(omissions)


def highest(items: tuple[ContextItem, ...], lattice: Lattice) -> Classification | None:
    levels = {i.classification for i in items}
    if not levels:
        return cast(Classification, lattice.default)
    return next(
        (level for level in levels if levels <= lattice.lower.get(level, frozenset())), None
    )


async def fit(
    ctx: RequestContext,
    selection: Selection,
    budget: ContextBudget,
    lattice: Lattice,
    model: str,
    counter: CountTokens,
    estimator: CountTokens | None,
    strategies: Strategies,
    output_schema: JsonObject | None = None,
) -> tuple[Selection, TokenUsage] | ContextBlock:
    decision = selection.gate.report.decision
    try:
        ordered, duplicates = strategies.apply(selection.items)
    except Exception:
        return ContextBlock(reason="strategy", decision=decision)

    async def measure(
        content: str, classification: Classification, schema: JsonObject | None = None
    ) -> TokenUsage:
        request = ModelRequest(
            model=model,
            classification=classification,
            messages=(ModelMessage(role="user", content=content),),
            output_schema=schema,
        )
        usage = await counter(ctx, request)
        if usage.count is None and estimator is not None:
            estimate = await estimator(ctx, request)
            if estimate.basis == "estimated" and estimate.estimator:
                return estimate
        return usage

    counted = []
    for item in ordered:
        usage = await measure(item_frame(item), item.classification)
        if usage.count is None:
            return ContextBlock(reason="unknown_count", decision=decision)
        counted.append(
            ContextItem.model_validate_json(
                canonical_json(
                    item.model_dump(mode="json") | {"tokens": usage.model_dump(mode="json")}
                )
            )
        )
    omissions = [*selection.omissions, *duplicates]
    while True:
        items = tuple(counted)
        level = highest(items, lattice)
        if level is None:
            return ContextBlock(reason="classification", decision=decision)
        current = replace(selection, items=items, omissions=tuple(omissions), classification=level)
        total = await measure(render(current, items), level, output_schema)
        if total.count is None:
            return ContextBlock(reason="unknown_count", decision=decision)
        if budget.maximum is None or total.count <= budget.maximum:
            return current, total
        if not counted or counted[-1].pinned:
            return ContextBlock(
                reason="budget",
                decision=decision,
                shortfall=TokenUsage(
                    basis=total.basis, estimator=total.estimator, count=total.count - budget.maximum
                ),
            )
        dropped = counted.pop()
        omissions.append(
            ContextOmission(evidence=dropped.evidence, locator=dropped.locator, reason="budget")
        )
