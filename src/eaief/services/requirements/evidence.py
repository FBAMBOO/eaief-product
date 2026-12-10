"""Evaluate readable catalogue records and pinned retrieval results in the gate's transaction."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, TypeAlias, cast

from pydantic import JsonValue, TypeAdapter, ValidationError

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import (
    Evidence,
    InformationObject,
    PolicyDecision,
    Requirement,
    RetrievalPlan,
    RetrievalResult,
    Source,
    TaskSpecification,
)
from eaief.model.base import Text
from eaief.model.information import LifecycleStatus
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import ENTITY_CANDIDATES, catalogue_data
from eaief.services.catalog import Catalogue
from eaief.services.catalog.conflicts import Comparison, Decision, agreement, cohort, comparator
from eaief.services.catalog.governance import SubjectKey, entries
from eaief.services.catalog.witnesses import Audience, authorized, in_span, observation
from eaief.services.retrieval.citations import current_object

Reason: TypeAlias = Literal[
    "conflicting", "unverified", "expired", "inaccessible", "unknown", "missing"
]
ORDER: tuple[Reason, ...] = (
    "conflicting",
    "unverified",
    "expired",
    "inaccessible",
    "unknown",
    "missing",
)
STANDING = (
    LifecycleStatus.RAW,
    LifecycleStatus.CANDIDATE,
    LifecycleStatus.VERIFIED,
    LifecycleStatus.ACCEPTED,
    LifecycleStatus.ACTIVE,
)


@dataclass(frozen=True)
class Match:
    reason: Reason | None
    evidence: tuple[Ref, ...] = ()
    conclusions: tuple[str, ...] = ()
    entity: str | None = None


def field(spec: TaskSpecification, key: str) -> JsonValue:
    if any(a.field == key for a in spec.ambiguities):
        return None
    if key in {"task_type", "objective", "subjects", "constraints", "criteria"}:
        return cast(JsonValue, spec.model_dump(mode="json")[key])
    return spec.fields.unpack().get(key) if spec.fields is not None else None


def freshness(now: datetime, observed: datetime | None, maximum: int | None) -> Reason | None:
    if maximum is None:
        return None
    if observed is None or observed > now:
        return "unknown"
    elapsed = (now - observed) // timedelta(microseconds=1)
    return "expired" if elapsed > maximum * 1_000_000 else None


_TEXT = TypeAdapter[str](Text)


def has_conclusion(value: JsonValue) -> bool:
    """A registered conclusion needs at least one scalar visible under the wire text contract."""
    if isinstance(value, dict):
        return any(has_conclusion(item) for item in value.values())
    if isinstance(value, list):
        return any(has_conclusion(item) for item in value)
    if isinstance(value, str):
        try:
            _TEXT.validate_python(value, strict=True)
        except ValidationError:
            return False
    return value is not None


@dataclass(frozen=True)
class Candidate:
    ref: Ref
    source: str
    conclusion: str
    entity: str | None


@dataclass
class EvidenceSearch:
    unit: SecurityUnit
    catalogue: Catalogue
    ctx: RequestContext
    view: Audience
    task: Ref
    at: datetime
    known: datetime
    now: datetime

    async def hits(
        self,
        refs: Sequence[Ref],
        requirement: Requirement,
        subjects: tuple[str, ...],
        predicate: str,
    ) -> tuple[list[RetrievalResult], bool]:
        results: list[RetrievalResult] = []
        unavailable = False
        for ref in refs:
            try:
                hit = await (await self.unit.repository(RetrievalResult)).get(ref)
                plan = await (await self.unit.repository(RetrievalPlan)).get(hit.plan)
                access = await (await self.unit.repository(PolicyDecision)).get(hit.access_decision)
            except MissingRecord:
                continue
            if (
                plan.task != self.task
                or plan.created_at > self.known
                or hit.created_at > self.known
                or hit.created_by != self.ctx.principal
                or plan.created_by != self.ctx.principal
                or access.action != "retrieval.query"
                or access.principal != self.ctx.principal
                or access.effect == "deny"
                or hit.source not in plan.sources
            ):
                continue
            if hit.outcome == "found":
                results.append(hit)
            elif (
                hit.outcome in {"unavailable", "inaccessible"}
                and hit.object_ref is None
                and not hit.evidence
            ):
                source = await (await self.unit.repository(Source)).get(hit.source)
                scope = source.authority
                if (
                    scope.domain == requirement.evidence_rule.authority.domain
                    and set(subjects) <= set(scope.subjects)
                    and predicate in scope.predicates
                ):
                    unavailable = True
        return results, unavailable

    async def match(
        self,
        spec: TaskSpecification,
        requirement: Requirement,
        retrieved: Sequence[Ref],
        resolved: Mapping[str, str | None] | None = None,
    ) -> Match:
        sel = requirement.selector
        if sel is None:
            return Match("unknown")
        vals = [
            resolved[k] if resolved is not None and k in resolved else field(spec, k)
            for k in sel.subject_fields
        ]
        if not all(isinstance(s, str) and s for s in vals):
            return Match("unknown")
        wanted = tuple(s for s in vals if isinstance(s, str))
        target = field(spec, sel.conclusion_field) if sel.conclusion_field else None
        if sel.conclusion_field and target is None:
            return Match("unknown")
        data = await catalogue_data(self.unit)
        mapped: dict[str, str] = {}
        if sel.entity_mapping:
            if len(wanted) != 1:
                return Match("unknown")
            for item in await entries(
                data, SubjectKey, ENTITY_CANDIDATES, digest(wanted[0]), self.known
            ):
                mapped[item.witness.id] = item.name
            identifiers = tuple(mapped)
        else:
            identifiers = await data.claim_candidates(wanted, sel.predicate, self.known)
        citations, unavailable = await self.hits(
            retrieved if sel.channel == "retrieval" else (), requirement, wanted, sel.predicate
        )
        reasons: set[Reason] = {"missing"}
        if unavailable:
            reasons.add("inaccessible")
        candidates: list[Candidate] = []
        rule = requirement.evidence_rule
        repo = await self.unit.repository(Evidence)
        for identifier in identifiers:
            hit = await observation(self.unit, self.view, await data.witness_hit(identifier))
            if not hit.readable or hit.withheld:
                continue
            # The original contains the registered claim; its closing revision records supersession.
            row = (await repo.history(identifier))[-1]
            subjects = (mapped[identifier],) if sel.entity_mapping else wanted
            if row.predicate != sel.predicate or set(row.subjects) != set(subjects):
                continue
            declaration = await data.witness_binding(identifier)
            if declaration is None:
                continue
            obj = await (await self.unit.repository(InformationObject)).get(row.object_ref)
            stale_passage = False
            if sel.channel == "retrieval":
                matches = [
                    c
                    for c in citations
                    if c.source.id == obj.provenance.source.id
                    and (
                        c.object_ref == row.object_ref
                        or (c.object_ref is None and hit.ref in c.evidence)
                    )
                ]
                live = [c for c in matches if "revoked" not in c.standing]
                if not live:
                    continue
                try:
                    _, current_labels = await current_object(
                        self.unit,
                        self.view,
                        row.object_ref,
                        (obj.provenance.source,),
                        True,
                        self.at,
                    )
                except MissingRecord:
                    continue
                if "revoked" in current_labels:
                    continue
                stale_passage = bool(current_labels) or all(
                    "expired" in c.standing or "superseded" in c.standing for c in live
                )
            ordered = await self.catalogue.registered_subjects(
                self.ctx, self.unit, hit.evidence, obj, declaration, sel.type_id, sel.type_revision
            )
            if ordered != subjects:
                continue
            if row.record_status == "withdrawn" or obj.lifecycle_status == LifecycleStatus.REVOKED:
                continue
            span = row.validity
            age = freshness(self.now, obj.provenance.retrieved_at, rule.max_age_seconds)
            if (
                stale_passage
                or (span.superseded_at is not None and span.superseded_at <= self.known)
                or not in_span(span.valid_from, span.valid_until, self.at)
                or obj.lifecycle_status == LifecycleStatus.SUPERSEDED
                or age == "expired"
            ):
                reasons.add("expired")
                continue
            if (
                not authorized(row)
                or not has_conclusion(json.loads(row.conclusion))
                or row.authority.domain != rule.authority.domain
                or not set(subjects) <= set(rule.authority.subjects)
                or row.predicate not in rule.authority.predicates
                or (sel.entity_mapping and row.record_status != "final")
                or (sel.record_status and row.record_status != sel.record_status)
                or rule.minimum_status not in STANDING
                or STANDING.index(obj.lifecycle_status) < STANDING.index(rule.minimum_status)
            ):
                reasons.add("unverified")
                continue
            if age is not None:
                reasons.add(age)
                continue
            candidates.append(
                Candidate(
                    hit.ref,
                    obj.provenance.source.id,
                    row.conclusion,
                    subjects[0] if sel.entity_mapping else None,
                )
            )
        candidates.sort(key=lambda c: (c.ref.id, c.ref.revision))
        if len({c.entity for c in candidates}) > 1:
            return Match("conflicting", tuple(c.ref for c in candidates))
        if len(candidates) > 1:
            refs = tuple(c.ref for c in candidates)
            comparison, deps = await comparator(
                self.unit, data, self.ctx.tenant, sel.predicate, self.at, self.known
            )
            for dep in deps:
                dependency = await observation(self.unit, self.view, await data.witness_hit(dep.id))
                if not dependency.readable or dependency.withheld:
                    comparison = Comparison()
                    break
            same, _ = agreement(tuple(c.conclusion for c in candidates), comparison)
            if not same:
                choices = await entries(
                    data, Decision, "conflict-decision", cohort(refs), self.known
                )
                winner = next(
                    (
                        d.prevailing
                        for d in reversed(choices)
                        if in_span(d.validity.valid_from, d.validity.valid_until, self.at)
                    ),
                    None,
                )
                if winner is None:
                    return Match("conflicting", tuple(c.ref for c in candidates))
                candidates = [c for c in candidates if c.ref == winner]
        if sel.conclusion_field:
            conclusion = canonical_json(target).decode()
            candidates = [c for c in candidates if c.conclusion == conclusion]
        if len({c.source for c in candidates}) >= rule.independent_sources:
            return Match(
                None,
                tuple(c.ref for c in candidates),
                tuple(c.conclusion for c in candidates),
                candidates[0].entity,
            )
        if candidates:
            reasons.add("unverified")
        return Match(next(r for r in ORDER if r in reasons))
