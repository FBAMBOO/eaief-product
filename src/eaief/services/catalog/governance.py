"""Immutable catalogue decisions and their references to byte-backed records."""

import json
from dataclasses import asdict
from datetime import datetime
from typing import Literal, TypeVar

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import Evidence, JsonObject, Relation, Validity
from eaief.model.base import Instant, Score, Text, Value
from eaief.model.references import EvidenceRef, RelationRef
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import CatalogueData
from eaief.services.policy import Enforcement
from eaief.services.registry.catalog import record_validation

from .witnesses import authorized

T = TypeVar("T", bound=Value)


async def entries(
    data: CatalogueData, model: type[T], kind: str, key: str | None, known: datetime
) -> tuple[T, ...]:
    return tuple(
        model.model_validate_json(canonical_json(row.unpack()))
        for row in await data.entries(kind, key, known)
    )


class Endpoint(Value):
    name: Text
    ref: Ref


class SubjectKey(Value):
    name: Text
    key: Text
    witness: EvidenceRef


class Edge(Value):
    subjects: tuple[Text, Text]
    value: Literal["same", "distinct"]
    basis: Literal["source", "human", "proposal"]
    witness: EvidenceRef
    source: Text
    relation: RelationRef | None = None
    confidence: Score | None = None
    validity: Validity


class RelationMarker(Value):
    subjects: tuple[Text, ...]
    predicate: Text
    relation: RelationRef
    witness: EvidenceRef
    validity: Validity


async def remember(
    data: CatalogueData, kind: str, key: str, identifier: str, at: Instant, model: Value
) -> None:
    await data.enter(kind, key, identifier, at, JsonObject(model.model_dump(mode="json")))


async def endpoint(
    data: CatalogueData, policy: Enforcement, ctx: RequestContext, name: str, at: Instant
) -> Ref:
    key = digest(name)
    found = await entries(data, Endpoint, "endpoint", key, at)
    if found:
        return found[0].ref
    ref = Ref("other_registered", policy.ids.new("ent"), 1, ctx.tenant)
    await remember(data, "endpoint", key, ref.id, at, Endpoint(name=name, ref=ref))
    return ref


async def relation(
    unit: SecurityUnit,
    data: CatalogueData,
    policy: Enforcement,
    ctx: RequestContext,
    left: str,
    right: str,
    predicate: str,
    witness: Ref,
    span: Validity,
) -> Ref:
    at = span.recorded_at
    source = await endpoint(data, policy, ctx, left, at)
    target = await endpoint(data, policy, ctx, right, at)
    record = Relation(
        id=policy.ids.new("rel"),
        revision=1,
        tenant=ctx.tenant,
        created_at=at,
        created_by=ctx.principal,
        source=source,
        target=target,
        predicate=predicate,
        evidence=(witness,),
        validity=span,
    )
    await (await unit.repository(Relation)).append(record, 0)
    ref = Ref("relation", record.id, 1, ctx.tenant)
    marker = RelationMarker(
        subjects=(left, right), predicate=predicate, relation=ref, witness=witness, validity=span
    )
    await remember(data, "relation", record.id, record.id, at, marker)
    await record_validation(
        unit, policy, ctx, ref, "Registered a relation with its byte-backed evidence."
    )
    return ref


async def project(
    unit: SecurityUnit,
    data: CatalogueData,
    policy: Enforcement,
    ctx: RequestContext,
    type_name: str,
    evidence: Evidence,
    source: Ref,
) -> None:
    if evidence.record_status != "final" or not authorized(evidence):
        return
    ref = Ref("evidence", evidence.id, 1, ctx.tenant)
    at = evidence.validity.recorded_at
    value = json.loads(evidence.conclusion)
    terms = evidence.subjects
    if type_name == "eaief.entity":
        await endpoint(data, policy, ctx, terms[0], at)
        await remember(
            data,
            "entity",
            digest(value["local_key"]),
            ref.id,
            at,
            SubjectKey(name=terms[0], key=value["local_key"], witness=ref),
        )
    elif type_name == "eaief.definition" and "comparison" in value:
        await data.enter("comparison", terms[0], ref.id, at, wire_ref(ref))
    elif type_name == "eaief.equivalence":
        linked = await relation(
            unit, data, policy, ctx, terms[0], terms[1], "equivalence", ref, evidence.validity
        )
        edge = Edge(
            subjects=(terms[0], terms[1]),
            value=value,
            basis="source",
            witness=ref,
            source=source.id,
            relation=linked,
            validity=evidence.validity,
        )
        await remember(data, "edge", source.id, ref.id, at, edge)
    elif type_name == "eaief.relation":
        if set(terms) != {value["source"], value["target"]}:
            raise InvalidValue("The relation endpoints must match the evidence subjects.")
        await relation(
            unit,
            data,
            policy,
            ctx,
            value["source"],
            value["target"],
            evidence.predicate,
            ref,
            evidence.validity,
        )


async def original(unit: SecurityUnit, ref: Ref, tenant: str) -> Evidence:
    if ref.kind != "evidence" or ref.tenant != tenant or ref.revision != 1:
        raise InvalidValue("Choose an original evidence revision in the current tenant.")
    return await (await unit.repository(Evidence)).get(ref)


async def visible(
    unit: SecurityUnit,
    ref: Ref,
    at: datetime,
    known: datetime,
    periods: dict[Ref, Validity] | None = None,
) -> bool:
    if periods is not None and ref in periods:
        span = periods[ref]
    else:
        revs = await (await unit.repository(Evidence)).history(ref.id)
        if not revs or ref.revision != 1 or ref.tenant != revs[0].tenant:
            raise StorageConflict("The catalogue witness is unavailable.")
        span = revs[-1].validity
        if periods is not None:
            periods[ref] = span
    return (
        span.recorded_at <= known
        and (span.superseded_at is None or known < span.superseded_at)
        and span.valid_from <= at
        and (span.valid_until is None or at < span.valid_until)
    )


def wire_ref(ref: Ref) -> JsonObject:
    return JsonObject({"ref": asdict(ref)})
