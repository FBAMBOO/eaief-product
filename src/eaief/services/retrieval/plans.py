"""Disclose a previously recorded index citation under current authority."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import (
    Conflict,
    InformationObject,
    JsonObject,
    PolicyDecision,
    Relation,
    RetrievalPlan,
    RetrievalResult,
)
from eaief.model.base import Instant
from eaief.ports import transaction
from eaief.ports.catalogue_storage import catalogue_data
from eaief.services.catalog.resolution import Snapshot, directed_candidates
from eaief.services.catalog.results import Resolution
from eaief.services.catalog.witnesses import audience, observation
from eaief.services.sources import Sources

from .citations import Standing, current_object
from .execution import Execution
from .external import ExternalSources
from .structured import CatalogueQuery

if TYPE_CHECKING:
    from . import GovernedIndex


_REF = TypeAdapter(Ref)
_RESOLUTION = TypeAdapter(Resolution)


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
    evidence: tuple[Ref, ...] = ()
    method_details: JsonObject | None = None


class Retrieval:
    """Read a stored index citation under the current reader's policy and object standing."""

    def __init__(
        self,
        index: GovernedIndex,
        *,
        sources: Sources | None = None,
        max_expansion_depth: int = 0,
        max_deadline_seconds: int = 30,
    ) -> None:
        if type(max_expansion_depth) is not int or max_expansion_depth < 0:
            raise InvalidValue("Configure a nonnegative relation expansion depth.")
        if type(max_deadline_seconds) is not int or max_deadline_seconds <= 0:
            raise InvalidValue("Configure a positive plan deadline ceiling.")
        self.max_deadline_seconds = max_deadline_seconds
        if sources is not None and sources.policy is not index.policy:
            raise InvalidValue("Use one authority for retrieval and named sources.")
        self.sources = sources
        self.index = index
        self.max_expansion_depth = max_expansion_depth

    async def execute(
        self, ctx: RequestContext, plan: RetrievalPlan
    ) -> tuple[RetrievalResult, ...]:
        """Authorize one immutable plan and commit every delivered result with its decision."""
        if plan.deadline_seconds is not None and plan.deadline_seconds > self.max_deadline_seconds:
            raise InvalidValue("The plan exceeds the configured deadline ceiling.")
        run = Execution(self.index, ctx, plan, self.max_expansion_depth, self.sources)
        await self.index.policy.enforce(
            ctx,
            "retrieval.query",
            run.target,
            store_retrieval=run.stage,
            prepare_retrieval=run.prepare,
            supported=frozenset({"verify_acl"}) if run.external is not None else frozenset(),
        )
        return tuple(run.delivered)

    async def read_result(
        self, ctx: RequestContext, reference: Ref, *, as_of: Instant
    ) -> StoredCitation:
        """Recheck both revisions and explicit standing. Never release the old scores or counts."""
        policy = self.index.policy
        if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
            raise InvalidValue("Supply an explicit timezone-aware as_of.")
        decision = await policy.enforce(
            ctx,
            "retrieval.query",
            reference,
            supported=frozenset({"verify_acl"}) if self.sources is not None else frozenset(),
        )
        plan, citation, objects = await self._citation(ctx, reference, decision, as_of)
        if self.sources is None:
            return citation
        recorded: dict[Ref, list[tuple[Ref, str]]] = {citation.source: []}
        for ref, obj in objects.items():
            recorded.setdefault(obj.provenance.source, []).append((ref, obj.provenance.locator))
        external = ExternalSources(
            self.sources,
            self.index,
            ctx,
            plan,
            monotonic() + (plan.deadline_seconds or policy.timeout),
            {src: tuple(rows) for src, rows in recorded.items()},
        )
        await external.prepare(decision)
        # Revocation or object withdrawal during the external call must still take effect.
        _, citation, _ = await self._citation(ctx, reference, decision, as_of, external)
        return citation

    async def _citation(
        self,
        ctx: RequestContext,
        reference: Ref,
        decision: PolicyDecision,
        as_of: Instant,
        external: ExternalSources | None = None,
    ) -> tuple[RetrievalPlan, StoredCitation, dict[Ref, InformationObject]]:
        policy = self.index.policy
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
            objects: dict[Ref, InformationObject] = {}
            if external is not None:
                await external.refresh(unit)
                if any(r.inaccessible or r.unavailable for r in external.reads.values()):
                    raise MissingRecord("Retrieval result unavailable.")
            standing: tuple[Standing, ...] = ()
            if saved.object_ref is not None:
                objects[saved.object_ref], standing = await current_object(
                    unit, view, saved.object_ref, (saved.source,), plan.history, as_of
                )
            elif saved.outcome == "found" and saved.method not in ("catalogue", "relation"):
                raise MissingRecord("Retrieval result unavailable.")
            if saved.evidence:
                data = await catalogue_data(unit)
                for ref in saved.evidence:
                    witness = await observation(unit, view, await data.witness_hit(ref.id))
                    if witness.ref != ref or not witness.readable or witness.withheld:
                        raise MissingRecord("Retrieval result unavailable.")
                    ref = witness.evidence.object_ref
                    objects[ref], _ = await current_object(
                        unit, view, ref, plan.sources, plan.history, as_of
                    )
            if external is not None:
                for obj in objects.values():
                    if not await external.admits(obj):
                        raise MissingRecord("Retrieval result unavailable.")
            details = saved.method_details.unpack() if saved.method_details else {}
            details.pop("verification_bound_reached", None)
            if saved.method == "catalogue" and "resolution" in details:
                resolution = _RESOLUTION.validate_json(canonical_json(details["resolution"]))
                if resolution.witnesses != saved.evidence:
                    raise MissingRecord("Retrieval result unavailable.")
                if resolution.kind == "conflict" and resolution.conflict is not None:
                    conflict = await (await unit.repository(Conflict)).get(resolution.conflict)
                    if not set(conflict.witnesses) <= set(saved.evidence):
                        raise MissingRecord("Retrieval result unavailable.")
            if saved.method == "relation" and saved.outcome == "found":
                path = details.get("relation_path")
                if not isinstance(path, list) or not path or plan.catalogue_query is None:
                    raise MissingRecord("Retrieval result unavailable.")
                query = CatalogueQuery.model_validate_json(
                    canonical_json(plan.catalogue_query.unpack())
                )
                latest = policy.clock.now()
                current = await Snapshot(unit, await catalogue_data(unit), view, latest).at(
                    as_of, latest
                )
                subject = query.subjects[0]
                for wire in path:
                    ref = _REF.validate_json(canonical_json(wire))
                    link = await (await unit.repository(Relation)).get(ref)
                    _, _, edges = await directed_candidates(current, subject, query.predicate)
                    supported = next(
                        (
                            m
                            for m, witnesses in edges
                            if m.relation == ref and set(witnesses) <= set(saved.evidence)
                        ),
                        None,
                    )
                    if supported is None or not set(link.evidence) <= set(saved.evidence):
                        raise MissingRecord("Retrieval result unavailable.")
                    subject = supported.subjects[-1]
                if details.get("target") != subject:
                    raise MissingRecord("Retrieval result unavailable.")
            citation = StoredCitation(
                reference,
                saved.plan,
                saved.source,
                saved.access_decision,
                saved.object_ref,
                saved.locator,
                saved.outcome,
                saved.method,
                standing,
                saved.evidence,
                JsonObject(details) if details else None,
            )
            return plan, citation, objects
