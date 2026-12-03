"""Disclose a previously recorded index citation under current authority."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import TYPE_CHECKING, Literal

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue, MissingRecord, OperationTimeout
from eaief.kernel.refs import Ref
from eaief.model import (
    InformationObject,
    JsonObject,
    PolicyDecision,
    RetrievalPlan,
    RetrievalResult,
    SearchQuery,
)
from eaief.model.base import Instant
from eaief.model.information import LifecycleStatus
from eaief.model.object_access import Audience, readable
from eaief.model.policy import reference as decision_ref
from eaief.ports import SecurityUnit, transaction
from eaief.ports.index_storage import index_data, query_budget, validate_query
from eaief.ports.ranking import checked_rerank
from eaief.ports.source_storage import source_data
from eaief.services.catalog.witnesses import audience
from eaief.services.sources.objects import object_head

if TYPE_CHECKING:
    from . import GovernedIndex

Standing = Literal["superseded", "revoked", "expired"]


@dataclass(frozen=True)
class StoredCitation:
    """A permitted recorded citation. Historical ranking aggregates are private to the execution."""

    result: Ref
    plan: Ref
    source: Ref
    access_decision: Ref
    object_ref: Ref | None
    locator: str | None
    outcome: str
    method: str | None
    standing: tuple[Standing, ...]


class Retrieval:
    """Read a stored index citation under the current reader's policy and object standing."""

    def __init__(self, index: GovernedIndex) -> None:
        self.index = index

    async def execute(
        self, ctx: RequestContext, plan: RetrievalPlan
    ) -> tuple[RetrievalResult, ...]:
        """Authorize one immutable plan and commit every delivered result with its decision."""
        if (
            plan.tenant != ctx.tenant
            or plan.created_by != ctx.principal
            or plan.revision != 1
            or any(ref.tenant != ctx.tenant for ref in (plan.task, plan.budget, *plan.sources))
            or not plan.sources
            or len(set(plan.sources)) != len(plan.sources)
            or not plan.methods
            or len(set(plan.methods)) != len(plan.methods)
            or plan.as_of is None
            or plan.deadline_seconds is None
        ):
            raise InvalidValue(
                "Supply a local first revision, sources, methods, as_of and a deadline."
            )
        if any(stop not in {"limit", "deadline", "first_result"} for stop in plan.stop_conditions):
            raise InvalidValue("Unsupported retrieval stop condition.")
        if set(plan.methods) - {"lexical", "vector"}:
            raise InvalidValue("Unsupported retrieval method.")
        method: Literal["lexical", "vector", "fused"] = (
            "fused"
            if len(plan.methods) == 2
            else "vector"
            if "vector" in plan.methods
            else "lexical"
        )
        template = SearchQuery(
            text=plan.query,
            as_of=plan.as_of,
            filters=plan.filters,
            history=plan.history,
            method=method,
            limit=plan.limit,
        )
        validate_query(template)
        deadline = monotonic() + plan.deadline_seconds
        target = Ref("retrieval_plan", plan.id, plan.revision, ctx.tenant)
        delivered: list[RetrievalResult] = []
        policy = self.index.policy

        async def stage(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
            view = await audience(unit, ctx, decision.policy_epoch)
            data = await index_data(unit)
            position = (await data.state()).sequence
            await (await unit.repository(RetrievalPlan)).append(plan, 0)
            results = await unit.repository(RetrievalResult)
            remaining = plan.limit
            unavailable = 0
            for source in plan.sources:
                if remaining == 0:
                    break
                cap = min(remaining, plan.per_source_limit)
                query = SearchQuery(
                    text=template.text,
                    as_of=template.as_of,
                    filters=template.filters,
                    history=template.history,
                    method=template.method,
                    limit=cap,
                    sources=(source,),
                )
                failure = False
                try:
                    with query_budget(deadline):
                        if monotonic() >= deadline:
                            raise OperationTimeout("The retrieval deadline expired.")
                        hits = await self.index.method_hits(ctx, data, view, query)
                        if self.index.reranker is not None:
                            hits = await checked_rerank(self.index.reranker, ctx, query, hits)
                        if monotonic() >= deadline:
                            raise OperationTimeout("The retrieval deadline expired.")
                except (OperationTimeout, ConfigurationError):
                    hits = ()
                    failure = True
                    unavailable += 1
                if "first_result" in plan.stop_conditions:
                    hits = hits[:1]
                for hit in hits or (None,):
                    saved = RetrievalResult(
                        tenant=ctx.tenant,
                        id=policy.ids.new("rtr"),
                        revision=1,
                        created_at=policy.clock.now(),
                        created_by=ctx.principal,
                        plan=target,
                        source=source,
                        access_decision=decision_ref(decision),
                        outcome="unavailable" if failure else "empty" if hit is None else "found",
                        evidence=(),
                        method=method,
                        object_ref=hit.revision_ref if hit else None,
                        locator=hit.locator if hit else None,
                        standing=hit.standing if hit else (),
                        score=hit.score if hit else None,
                        method_scores=hit.method_scores if hit else (),
                        notice_position=position,
                        returned=len(hits),
                        shortfall=cap - len(hits),
                    )
                    await results.append(saved, 0)
                    delivered.append(saved)
                remaining -= len(hits)
                if hits and "first_result" in plan.stop_conditions:
                    break
            return JsonObject(
                {
                    "retrieval_plan": plan.id,
                    "results_consumed": plan.limit - remaining,
                    "unavailable_methods": unavailable,
                    "notice_position": position,
                }
            )

        await policy.enforce(ctx, "retrieval.query", target, store_retrieval=stage)
        return tuple(delivered)

    async def read_result(
        self, ctx: RequestContext, reference: Ref, *, as_of: Instant
    ) -> StoredCitation:
        """Recheck both revisions and explicit standing. Never release the old scores or counts."""
        policy = self.index.policy
        decision = await policy.enforce(ctx, "retrieval.query", reference)
        if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
            raise InvalidValue("Supply an explicit timezone-aware as_of.")
        async with transaction(policy.store, ctx, write=False) as unit:
            view = await audience(unit, ctx, decision.policy_epoch)
            saved = await (await unit.repository(RetrievalResult)).get(reference)
            plan = await (await unit.repository(RetrievalPlan)).get(saved.plan)
            original = await (await unit.repository(PolicyDecision)).get(saved.access_decision)
            if (
                saved.created_by != ctx.principal
                or plan.created_by != ctx.principal
                or saved.source not in plan.sources
                or original.principal != ctx.principal
                or original.action != "retrieval.query"
                or original.effect == "deny"
            ):
                raise MissingRecord("Retrieval result unavailable.")
            standing = await self._standing(unit, view, saved, plan.history, as_of)
            return StoredCitation(
                reference,
                saved.plan,
                saved.source,
                saved.access_decision,
                saved.object_ref,
                saved.locator,
                saved.outcome,
                saved.method,
                standing,
            )

    @staticmethod
    async def _standing(
        unit: SecurityUnit, view: Audience, saved: RetrievalResult, history: bool, as_of: datetime
    ) -> tuple[Standing, ...]:
        if saved.evidence or (
            saved.outcome == "found"
            and (
                saved.object_ref is None
                or saved.locator is None
                or saved.method not in ("lexical", "vector", "fused")
            )
        ):
            raise MissingRecord("Retrieval result unavailable.")
        if saved.object_ref is None:
            return ()
        repo = await unit.repository(InformationObject)
        obj = await repo.get(saved.object_ref)
        head = await object_head(
            await source_data(unit), obj.provenance.source, obj.provenance.locator
        )
        if (
            head is None
            or head.object_ref.id != obj.id
            or head.deleted
            or head.withheld
            or saved.source != obj.provenance.source
            or not readable(view, obj)
            or not readable(view, await repo.get(head.object_ref))
            or as_of < obj.validity.valid_from
        ):
            raise MissingRecord("Retrieval result unavailable.")
        labels: list[Standing] = []
        if (
            head.object_ref != saved.object_ref
            or obj.lifecycle_status == LifecycleStatus.SUPERSEDED
        ):
            labels.append("superseded")
        if obj.lifecycle_status == LifecycleStatus.REVOKED:
            labels.append("revoked")
        if obj.validity.valid_until is not None and obj.validity.valid_until <= as_of:
            labels.append("expired")
        if labels and not history:
            raise MissingRecord("Retrieval result unavailable.")
        return tuple(labels)
