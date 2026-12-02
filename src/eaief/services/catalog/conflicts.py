"""Persist, decide and reopen contradictions without editing their original witnesses."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import JsonValue

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import IllegalTransition, InvalidValue, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import Conflict, Evidence, Validity
from eaief.model.base import Value
from eaief.model.events import Event, StateChange
from eaief.model.references import ConflictRef, EvidenceRef
from eaief.model.state_machines import transition
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import CatalogueData
from eaief.services.policy import Enforcement
from eaief.services.registry.catalog import notice, record_validation

from .governance import Edge, entries, original, remember
from .matching import IdentityGraph
from .results import ordered
from .witnesses import audience, authorized, in_span, observation

FIRST = datetime.min.replace(tzinfo=UTC)
LAST = datetime.max.replace(tzinfo=UTC)


class Comparison(Value):
    mode: Literal["exact", "casefold", "absolute_tolerance"] = "exact"
    tolerance: float = 0.0


def agreement(values: tuple[str, ...], rule: Comparison) -> tuple[bool, JsonValue]:
    distinct = sorted(set(values))
    value: JsonValue = json.loads(distinct[0])
    if len(distinct) == 1:
        return True, value
    decoded = [json.loads(s) for s in distinct]
    if rule.mode == "casefold" and all(isinstance(v, str) for v in decoded):
        return len({v.casefold() for v in decoded}) == 1, value
    if rule.mode == "absolute_tolerance" and all(type(v) in (int, float) for v in decoded):
        numbers = [Decimal(str(v)) for v in decoded]
        return max(numbers) - min(numbers) <= Decimal(str(rule.tolerance)), value
    return False, None


class Opening(Value):
    conflict: ConflictRef
    witnesses: tuple[EvidenceRef, ...]


class Decision(Value):
    conflict: ConflictRef
    prevailing: EvidenceRef
    validity: Validity


def cohort(refs: tuple[Ref, ...]) -> str:
    return digest([r.id for r in ordered(refs)])


async def comparator(
    unit: SecurityUnit,
    data: CatalogueData,
    tenant: str,
    predicate: str,
    at: datetime,
    known: datetime,
) -> tuple[Comparison, tuple[Ref, ...]]:
    if predicate == "definition" or not await data.entries("comparison", predicate, known):
        return Comparison(), ()
    rows = await data.applicable((predicate,), "definition", at, known)
    definitions = []
    for hit in rows:
        ref = Ref("evidence", hit.identifier, 1, tenant)
        e = await original(unit, ref, ref.tenant)
        if e.record_status == "final" and authorized(e):
            definitions.append((ref, e))
    if not definitions:
        return Comparison(), ()
    values = {e.conclusion for _, e in definitions}
    refs = ordered(tuple(ref for ref, _ in definitions))
    if len(values) != 1:
        return Comparison(), refs
    return Comparison.model_validate_json(
        json.dumps(json.loads(values.pop()).get("comparison", {}))
    ), refs


async def publish_transition(
    unit: SecurityUnit,
    policy: Enforcement,
    ctx: RequestContext,
    record: Conflict,
    previous: str,
    reason: str,
) -> None:
    current = transition("conflict", previous, record.status)
    at = record.created_at
    event = Event(
        id=policy.ids.new("evt"),
        tenant=ctx.tenant,
        revision=1,
        createdat=at,
        createdby=ctx.principal,
        time=at,
        subject=record.id,
        source="urn:eaief:catalogue",
        type=f"eaief.conflict.{previous}_to_{current}.v1",
        data=StateChange(kind="transition", previous=previous, current=current, reason=reason),
    )
    await (await unit.outbox()).append(event)


async def open_conflict(
    unit: SecurityUnit,
    data: CatalogueData,
    policy: Enforcement,
    ctx: RequestContext,
    subjects: tuple[str, ...],
    predicate: str,
    refs: tuple[Ref, ...],
    now: datetime,
    at: datetime,
) -> None:
    refs = ordered(refs)
    key = cohort(refs)
    if await data.entries("conflict", key, now):
        return
    target_key = digest([[*subjects], predicate])
    repo = await unit.repository(Conflict)
    old = None
    for item in reversed(await entries(data, Opening, "conflict-claim", target_key, now)):
        latest = (await repo.history(item.conflict.id))[-1]
        if latest.status != "resolved":
            continue
        prior = await entries(data, Decision, "conflict-decision", cohort(latest.witnesses), now)
        if any(in_span(d.validity.valid_from, d.validity.valid_until, at) for d in prior):
            old = latest
            break
    revision = old.revision + 1 if old else 1
    record = Conflict(
        id=old.id if old else policy.ids.new("cnf"),
        tenant=ctx.tenant,
        revision=revision,
        created_at=now,
        created_by=ctx.principal,
        subjects=subjects,
        predicate=predicate,
        witnesses=refs,
        status="open",
    )
    await repo.append(record, revision - 1)
    if old:
        await publish_transition(
            unit, policy, ctx, record, old.status, "Further contradicting evidence."
        )
    target = Ref("conflict", record.id, revision, ctx.tenant)
    item = Opening(conflict=target, witnesses=refs)
    await remember(data, "conflict", key, key, now, item)
    await remember(data, "conflict-claim", target_key, key, now, item)
    await notice(
        unit,
        policy,
        ctx,
        target,
        "eaief.conflict.opened.v1",
        "Contradictory authoritative evidence.",
        refs,
    )


async def project_conflicts(
    unit: SecurityUnit,
    data: CatalogueData,
    policy: Enforcement,
    ctx: RequestContext,
    added: tuple[Evidence, ...],
    now: datetime,
    *,
    all_claims: bool = False,
) -> None:
    if all_claims:
        added = await (await unit.repository(Evidence)).list()
    if not added:
        return
    edges = await entries(data, Edge, "edge", None, now)
    graphs: dict[datetime, IdentityGraph] = {}
    evidence_by_id: dict[str, Evidence] = {e.id: e for e in added if e.revision == 1}
    checked = set()
    for item in added:
        if item.record_status != "final" or not authorized(item) or item.predicate == "equivalence":
            continue
        span = item.validity
        scope = (item.subjects, item.predicate, span.valid_from, span.valid_until)
        if scope in checked:
            continue
        checked.add(scope)
        broad = bool(edges)
        ids = await data.overlapping(
            None if broad else item.subjects, item.predicate, span.valid_from, span.valid_until, now
        )
        if len(ids) < 2:
            continue
        candidates = []
        for identifier in ids:
            if identifier not in evidence_by_id:
                evidence_by_id[identifier] = await original(
                    unit, Ref("evidence", identifier, 1, ctx.tenant), ctx.tenant
                )
            candidates.append(evidence_by_id[identifier])
        rows = [e for e in candidates if authorized(e) and e.record_status == "final"]
        points = {span.valid_from}
        for validity in [*(e.validity for e in rows), *(e.validity for e in edges)]:
            points.update(
                t
                for t in (validity.valid_from, validity.valid_until)
                if t and in_span(span.valid_from, span.valid_until, t)
            )
        for at in points:
            if at not in graphs:
                graphs[at] = (
                    await IdentityGraph.load(unit, data, at, now) if broad else IdentityGraph()
                )
            graph = graphs[at]
            names, _, ambiguous = graph.map(item.subjects)
            if ambiguous:
                continue
            group = []
            for e in rows:
                linked, _, blocked = graph.map(e.subjects)
                if (
                    not blocked
                    and names == linked
                    and in_span(e.validity.valid_from, e.validity.valid_until, at)
                ):
                    group.append(e)
            if len(group) < 2:
                continue
            rule, _ = await comparator(unit, data, ctx.tenant, item.predicate, at, now)
            same, _ = agreement(tuple(e.conclusion for e in group), rule)
            if not same:
                refs = tuple(Ref("evidence", e.id, 1, ctx.tenant) for e in group)
                await open_conflict(unit, data, policy, ctx, names, item.predicate, refs, now, at)


async def decide(
    unit: SecurityUnit,
    data: CatalogueData,
    policy: Enforcement,
    ctx: RequestContext,
    target: Ref,
    prevailing: Ref,
    start: datetime,
    end: datetime | None,
    at: datetime,
) -> Ref:
    repo = await unit.repository(Conflict)
    conflict = await repo.get(target)
    latest = (await repo.history(target.id))[-1]
    if conflict != latest:
        raise IllegalTransition("Only the current open conflict may be resolved.")
    transition("conflict", conflict.status, "resolved")
    if prevailing not in conflict.witnesses:
        raise InvalidValue("The prevailing witness must belong to this conflict.")
    span = Validity(valid_from=start, valid_until=end, recorded_at=at)
    view = await audience(unit, ctx)
    for ref in conflict.witnesses:
        row = await observation(unit, view, await data.witness_hit(ref.id))
        if not row.readable or row.withheld:
            raise PolicyDenied("A conflict decision requires access to every competing witness.")
        ev = (await (await unit.repository(Evidence)).history(ref.id))[-1].validity
        if (
            ev.superseded_at is not None
            or start < ev.valid_from
            or (ev.valid_until is not None and (end is None or end > ev.valid_until))
        ):
            raise InvalidValue(
                "The decision span must be covered by all current competing witnesses."
            )
    new = Conflict(
        id=conflict.id,
        tenant=ctx.tenant,
        revision=target.revision + 1,
        created_at=at,
        created_by=ctx.principal,
        subjects=conflict.subjects,
        predicate=conflict.predicate,
        witnesses=conflict.witnesses,
        status="resolved",
    )
    await repo.append(new, target.revision)
    await publish_transition(
        unit,
        policy,
        ctx,
        new,
        conflict.status,
        "A prevailing witness was selected for the recorded validity span.",
    )
    result = Ref("conflict", new.id, new.revision, ctx.tenant)
    await remember(
        data,
        "conflict-decision",
        cohort(conflict.witnesses),
        result.id,
        at,
        Decision(conflict=result, prevailing=prevailing, validity=span),
    )
    await record_validation(
        unit,
        policy,
        ctx,
        result,
        "Applied the prevailing witness within the recorded decision span.",
    )
    return result
