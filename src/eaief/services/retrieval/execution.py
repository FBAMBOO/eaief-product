"""Apply declared plan limits and persist the delivered method outcomes in one ordinary policy write."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Literal

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue, MissingRecord, OperationTimeout
from eaief.kernel.refs import Ref
from eaief.model import (
    IndexHit,
    InformationObject,
    JsonObject,
    PolicyDecision,
    RetrievalPlan,
    RetrievalResult,
    SearchQuery,
)
from eaief.model.object_access import Audience
from eaief.model.policy import reference
from eaief.ports import SecurityUnit
from eaief.ports.index_storage import (
    IndexData,
    SegmentStamp,
    index_data,
    query_budget,
    retrieval_snapshot,
    validate_query,
)
from eaief.ports.ranking import checked_rerank
from eaief.services.catalog.witnesses import audience
from eaief.services.policy.enforcement import MAX_RETRIEVAL_PREPARATIONS
from eaief.services.sources import Sources

from .citations import Standing, current_object, document_label, witness_objects
from .external import ExternalSources, SourceRead
from .structured import CatalogueQuery, check_time, structured_results

if TYPE_CHECKING:
    from . import GovernedIndex

Method = Literal["lexical", "vector", "fused", "catalogue", "relation", "live"]
Outcome = Literal["found", "empty", "unavailable", "inaccessible"]


@dataclass(frozen=True)
class Item:
    source: Ref
    method: Method
    outcome: Outcome
    hit: IndexHit | None = None
    evidence: tuple[Ref, ...] = ()
    details: JsonObject | None = None
    object_ref: Ref | None = None
    locator: str | None = None
    standing: tuple[Standing, ...] = ()


class Execution:
    def __init__(
        self,
        index: GovernedIndex,
        ctx: RequestContext,
        plan: RetrievalPlan,
        max_depth: int,
        sources: Sources | None = None,
    ):
        self.index = index
        self.ctx = ctx
        self.plan = plan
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
        if "live" in plan.methods and sources is None:
            raise InvalidValue("Live retrieval needs a configured source capture.")
        structured = bool(set(plan.methods) & {"catalogue", "relation"})
        if structured != (plan.catalogue_query is not None) or plan.expansion_depth > max_depth:
            raise InvalidValue(
                "Supply the structured catalogue query and a configured expansion depth."
            )
        self.catalogue = (
            CatalogueQuery.model_validate_json(canonical_json(plan.catalogue_query.unpack()))
            if plan.catalogue_query is not None
            else None
        )
        if self.catalogue and (not self.catalogue.subjects or plan.filters):
            raise InvalidValue(
                "Structured retrieval requires subjects and supports no object filters."
            )
        validate_query(
            SearchQuery(text=plan.query, filters=plan.filters, limit=plan.limit, as_of=plan.as_of)
        )
        self.started = monotonic()
        self.deadline = self.started + plan.deadline_seconds
        self.external = (
            ExternalSources(sources, index, ctx, plan, self.deadline)
            if sources is not None
            else None
        )
        if "live" in plan.methods and plan.filters:
            raise InvalidValue("Live connector search supports no object lifecycle filters.")
        self.target = Ref("retrieval_plan", plan.id, plan.revision, ctx.tenant)
        self.used: Counter[Ref] = Counter()
        self.delivered: list[RetrievalResult] = []
        self.preparations = 0
        self.embeddings: dict[tuple[Ref, str], SegmentStamp | None] = {}
        self.details: JsonObject | None = None
        self.prepared_for: Ref | None = None

    @property
    def remaining(self) -> int:
        return self.plan.limit - self.used.total()

    def group_order(self) -> list[Method]:
        groups: list[Method] = []
        hybrid = "lexical" in self.plan.methods and "vector" in self.plan.methods
        for name in self.plan.methods:
            method: Method = "fused" if hybrid and name in ("lexical", "vector") else name
            if method not in groups:
                groups.append(method)
        return groups

    async def index_items(
        self,
        data: IndexData,
        view: Audience,
        method: Literal["lexical", "vector", "fused"],
        source: Ref,
        cap: int,
    ) -> list[Item]:
        p = self.plan
        query = SearchQuery(
            text=p.query,
            as_of=p.as_of,
            filters=p.filters,
            history=p.history,
            method=method,
            limit=cap,
            sources=(source,),
        )
        try:
            restriction = (
                self.external.reads[source].verified if self.external is not None else None
            )
            with query_budget(self.deadline), data.verified(restriction):
                check_time(self.deadline)
                hits = await self.index.method_hits(self.ctx, data, view, query, plan=self.target)
                if self.index.reranker is not None:
                    hits = await checked_rerank(self.index.reranker, self.ctx, query, hits)
                check_time(self.deadline)
        except (OperationTimeout, ConfigurationError):
            return [Item(source, method, "unavailable")]
        return [Item(source, method, "found", hit) for hit in hits] or [
            Item(source, method, "empty")
        ]

    async def observe(
        self,
        unit: SecurityUnit,
        decision: PolicyDecision,
        items: list[Item],
        cap: int,
        position: int,
    ) -> None:
        admitted = []
        for item in items:
            if item.outcome == "found":
                if not self.remaining or self.used[item.source] >= self.plan.per_source_limit:
                    continue
                self.used[item.source] += 1
            admitted.append(item)
            if item.outcome == "found" and "first_result" in self.plan.stop_conditions:
                break
        returned = sum(item.outcome == "found" for item in admitted)
        for item in admitted:
            hit = item.hit
            details = item.details
            object_ref = hit.revision_ref if hit else item.object_ref
            if object_ref is not None and details is None:
                obj = await (await unit.repository(InformationObject)).get(object_ref)
                details = await document_label(unit, obj)
            if item.method == "fused":
                fields = details.unpack() if details is not None else {}
                details = JsonObject(
                    fields
                    | {
                        "fusion": {
                            "method": "reciprocal-rank",
                            "constant": self.index.fusion_constant,
                            "tie_rule": self.index.fusion_tie,
                        }
                    }
                )
            if self.external is not None and self.external.reads[item.source].bound:
                extra = details.unpack() if details is not None else {}
                details = JsonObject(extra | {"verification_bound_reached": True})
            saved = RetrievalResult(
                tenant=self.ctx.tenant,
                id=self.index.policy.ids.new("rtr"),
                revision=1,
                created_at=self.index.policy.clock.now(),
                created_by=self.ctx.principal,
                plan=self.target,
                source=item.source,
                access_decision=reference(decision),
                outcome=item.outcome,
                evidence=item.evidence,
                method=item.method,
                object_ref=object_ref,
                locator=hit.locator if hit else item.locator,
                standing=hit.standing if hit else item.standing,
                score=hit.score if hit else None,
                method_scores=hit.method_scores if hit else (),
                notice_position=position,
                returned=returned,
                shortfall=cap - returned,
                method_details=details,
            )
            self.delivered.append(saved)

    def stopped(self) -> bool:
        return self.remaining == 0 or (
            "first_result" in self.plan.stop_conditions and bool(self.used)
        )

    async def structured_items(
        self,
        unit: SecurityUnit,
        view: Audience,
        decision: PolicyDecision,
        method: Literal["catalogue", "relation"],
    ) -> list[Item]:
        assert self.catalogue is not None
        outcomes = []
        available = []
        for source in self.plan.sources:
            if self.used[source] >= self.plan.per_source_limit:
                continue
            access = self.external.reads[source] if self.external else SourceRead()
            if access.inaccessible or access.unavailable:
                outcomes.append(
                    Item(source, method, "inaccessible" if access.inaccessible else "unavailable")
                )
            else:
                available.append(source)
        if not available:
            return outcomes
        try:
            check_time(self.deadline)
            rows = await structured_results(
                unit,
                view,
                self.plan,
                self.catalogue,
                decision.created_at,
                self.deadline,
                method,
                self.remaining,
                self.external.admits if self.external else None,
            )
            check_time(self.deadline)
        except OperationTimeout:
            return [*outcomes, Item(available[0], method, "unavailable")]
        if not rows:
            return [*outcomes, Item(available[0], method, "empty")]
        for row in rows:
            source = row.source if row.evidence else available[0]
            if source in available:
                outcomes.append(
                    Item(
                        source,
                        method,
                        "found" if row.found else "empty",
                        evidence=row.evidence,
                        details=row.details,
                    )
                )
        return outcomes

    async def prepare(self, decision: PolicyDecision) -> None:
        self.preparations += 1
        self.embeddings.clear()
        self.delivered.clear()
        self.used.clear()
        if self.external is not None:
            await self.external.prepare(decision)
        async with retrieval_snapshot(self.index.policy.store, self.ctx) as unit:
            data = await index_data(unit)
            state = await data.state()
            self.prepared_for = reference(decision)
            await self.observe_methods(unit, decision, data, state.sequence)
            for result in self.delivered:
                if result.method in ("fused", "vector") and result.object_ref and result.locator:
                    key = (result.object_ref, result.locator)
                    self.embeddings[key] = await data.segment_stamp(
                        state.generation, *key, vector=True
                    )
            self.details = self.audit_details(state.sequence)

    async def observe_methods(
        self, unit: SecurityUnit, decision: PolicyDecision, data: IndexData, position: int
    ) -> None:
        p = self.plan
        view = await audience(unit, self.ctx, decision.policy_epoch)
        if self.external is not None:
            await self.external.refresh(unit)
        for method in self.group_order():
            if self.stopped():
                break
            if method in ("catalogue", "relation"):
                items = await self.structured_items(unit, view, decision, method)
                await self.observe(unit, decision, items, self.remaining, position)
            elif method in ("vector", "fused", "lexical", "live"):
                for source in p.sources:
                    if self.stopped():
                        break
                    cap = min(self.remaining, p.per_source_limit - self.used[source])
                    if not cap:
                        continue
                    read = self.external.reads[source] if self.external else SourceRead()
                    if read.inaccessible:
                        items = [Item(source, method, "inaccessible")]
                    elif (
                        monotonic() >= self.deadline
                        or read.unavailable
                        or (method == "live" and read.live_unavailable)
                    ):
                        items = [Item(source, method, "unavailable")]
                    elif method == "live":
                        assert p.as_of is not None
                        items = []
                        for ref, locator in read.captured:
                            try:
                                _, standing = await current_object(
                                    unit, view, ref, (source,), p.history, p.as_of
                                )
                            except MissingRecord:
                                continue
                            items.append(
                                Item(
                                    source,
                                    method,
                                    "found",
                                    object_ref=ref,
                                    locator=locator,
                                    standing=standing,
                                )
                            )
                            if len(items) == cap:
                                break
                        if not items:
                            items = [Item(source, method, "empty")]
                    else:
                        items = await self.index_items(data, view, method, source, cap)
                    await self.observe(unit, decision, items, cap, position)
            else:
                raise InvalidValue("Unsupported retrieval method.")

    def audit_details(self, position: int) -> JsonObject:
        p = self.plan
        return JsonObject(
            {
                "retrieval_plan": p.id,
                "results_consumed": self.used.total(),
                "results_by_source": {source.id: self.used[source] for source in p.sources},
                "elapsed_seconds": max(0.0, monotonic() - self.started),
                "maximum_expansion_depth": max(
                    (
                        len(path)
                        for r in self.delivered
                        if r.method == "relation"
                        and r.method_details
                        and isinstance(
                            (path := r.method_details.unpack().get("relation_path")), list
                        )
                    ),
                    default=0,
                ),
                "unavailable_methods": sum(i.outcome == "unavailable" for i in self.delivered),
                "notice_position": position,
                "verifications_consumed": self.external.attempts if self.external else 0,
                "exclusions": dict(self.external.exclusions) if self.external else {},
            }
        )

    async def still_disclosable(self, unit: SecurityUnit, decision: PolicyDecision) -> bool:
        """Validate returned keys in the writer. Ranking and connector calls stay in prepare."""
        observed = [r for r in self.delivered if r.outcome in ("found", "empty")]
        if not observed:
            return True
        view = await audience(unit, self.ctx, decision.policy_epoch)
        data = await index_data(unit)
        generation = (await data.state()).generation
        p = self.plan
        assert p.as_of is not None
        objects: dict[Ref, InformationObject] = {}
        try:
            for result in observed:
                ref = result.object_ref
                if ref is not None:
                    objects[ref], standing = await current_object(
                        unit, view, ref, (result.source,), p.history, p.as_of
                    )
                    if standing != result.standing:
                        return False
                    if result.method in ("lexical", "vector", "fused"):
                        if result.locator is None:
                            return False
                        vector = result.method != "lexical"
                        current = await data.segment_stamp(
                            generation, ref, result.locator, vector=vector
                        )
                        if current is None or (
                            vector and current != self.embeddings[ref, result.locator]
                        ):
                            return False
                if result.evidence:
                    objects.update(
                        await witness_objects(
                            unit, view, result.evidence, p.sources, p.history, p.as_of
                        )
                    )
        except MissingRecord:
            return False
        if self.external is not None:
            sources = {r.source for r in observed} | {
                obj.provenance.source for obj in objects.values()
            }
            await self.external.refresh(unit, sources)
            if any(self.external.reads[source].inaccessible for source in sources):
                return False
            for obj in objects.values():
                if not await self.external.admits(obj):
                    return False
        return True

    def discard_unstable_results(self) -> None:
        """A repeated dependency change yields one zero-hit receipt per observed method/source."""
        receipts: dict[tuple[Ref, str | None], RetrievalResult] = {}
        for result in self.delivered:
            key = (result.source, result.method)
            if key in receipts:
                continue
            receipts[key] = RetrievalResult(
                tenant=result.tenant,
                id=result.id,
                revision=1,
                created_at=result.created_at,
                created_by=result.created_by,
                plan=self.target,
                access_decision=result.access_decision,
                source=result.source,
                method=result.method,
                evidence=(),
                outcome="inaccessible" if result.outcome == "inaccessible" else "unavailable",
                notice_position=result.notice_position,
                shortfall=min(self.plan.limit, self.plan.per_source_limit),
            )
        self.used.clear()
        self.delivered = list(receipts.values())
        self.details = self.audit_details(self.delivered[0].notice_position)

    async def stage(self, unit: SecurityUnit, decision: PolicyDecision) -> JsonObject | None:
        """Commit observations only for the current authority and the results' own dependencies."""
        if self.details is None or self.prepared_for != reference(decision):
            raise InvalidValue("No prepared observations for this decision.")
        if not await self.still_disclosable(unit, decision):
            if self.preparations < MAX_RETRIEVAL_PREPARATIONS:
                return None
            self.discard_unstable_results()
        await (await unit.repository(RetrievalPlan)).append(self.plan, 0)
        results = await unit.repository(RetrievalResult)
        for result in self.delivered:
            await results.append(result, 0)
        return self.details
