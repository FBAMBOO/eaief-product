"""Bitemporal resolution and disclosure of the witnesses on which the result depends."""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import JsonValue

from eaief.kernel.clock import as_utc
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, PolicyDenied, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import Evidence, InformationObject
from eaief.model.base import Instant, Value
from eaief.model.policy import Lattice, compiled_bundle
from eaief.model.references import ConflictRef, EvidenceRef
from eaief.ports import SecurityUnit, transaction
from eaief.ports.catalogue_storage import EvidenceHit, catalogue_data
from eaief.ports.source_storage import source_data
from eaief.services.policy.enforcement import authority
from eaief.services.registry.catalog import tenant_ref
from eaief.services.sources.objects import object_head

from .derivation import Derivation


class Fact(Value):
    """The canonical value supported by every applicable final authoritative witness."""

    kind: Literal["fact"] = "fact"
    value: JsonValue
    witnesses: tuple[EvidenceRef, ...]


class ConflictResult(Value):
    """Every applicable witness to incompatible values, in stable identifier order."""

    kind: Literal["conflict"] = "conflict"
    witnesses: tuple[EvidenceRef, ...]
    conflict: ConflictRef | None = None


class Unknown(Value):
    """A closed reason and the readable witnesses that explain it."""

    kind: Literal["unknown"] = "unknown"
    reason: Literal[
        "no_record",
        "no_authoritative_record",
        "not_final",
        "witness_withheld",
        "restricted",
        "ambiguous_subject",
    ]
    witnesses: tuple[EvidenceRef, ...] = ()


Resolution = Fact | ConflictResult | Unknown


@dataclass(frozen=True)
class Observation:
    ref: Ref
    evidence: Evidence
    readable: bool
    withheld: bool


def readable(caller: RequestContext, lattice: Lattice, obj: InformationObject) -> bool:
    clearance = caller.attributes.get("clearance", "public")
    audience = {caller.principal, *caller.roles}
    return (
        isinstance(clearance, str)
        and obj.classification in lattice.lower.get(clearance, frozenset())
        and (not obj.acl or not audience.isdisjoint(obj.acl))
    )


def resolve_observations(rows: tuple[Observation, ...]) -> Resolution:
    if not rows:
        return Unknown(reason="no_record")
    authoritative = [
        row
        for row in rows
        if row.evidence.predicate in row.evidence.authority.predicates
        and set(row.evidence.subjects) <= set(row.evidence.authority.subjects)
    ]
    candidates = [row for row in authoritative if row.evidence.record_status == "final"]
    explaining = candidates or authoritative or list(rows)
    witnesses = tuple(row.ref for row in explaining if row.readable and not row.withheld)
    if any(not row.readable for row in explaining):
        return Unknown(reason="restricted", witnesses=witnesses)
    if any(row.withheld for row in explaining):
        return Unknown(reason="witness_withheld", witnesses=witnesses)
    if not candidates:
        return Unknown(
            reason="not_final" if authoritative else "no_authoritative_record", witnesses=witnesses
        )
    conclusions = {row.evidence.conclusion for row in candidates}
    if len(conclusions) == 1:
        return Fact(value=json.loads(candidates[0].evidence.conclusion), witnesses=witnesses)
    return ConflictResult(witnesses=witnesses)


class Catalogue(Derivation):
    """Register evidence bindings, consume source notices, and resolve governed catalogue observations."""

    async def _observation(
        self,
        unit: SecurityUnit,
        caller: RequestContext,
        lattice: Lattice,
        hit: EvidenceHit,
        subjects: tuple[str, ...],
        predicate: str,
    ) -> Observation:
        ref = Ref("evidence", hit.identifier, 1, caller.tenant)
        evidence = await (await unit.repository(Evidence)).get(ref)
        if evidence.subjects != subjects or evidence.predicate != predicate:
            raise StorageIntegrity("A temporal index points to different evidence.")
        objects = await unit.repository(InformationObject)
        obj = await objects.get(evidence.object_ref)
        provenance = obj.provenance
        head = await object_head(await source_data(unit), provenance.source, provenance.locator)
        if head is None or head.object_ref.id != obj.id:
            raise StorageIntegrity("A catalogue witness has no matching source object head.")
        allowed = readable(caller, lattice, obj)
        if allowed and head.object_ref != evidence.object_ref:
            latest = await objects.get(head.object_ref)
            allowed = readable(caller, lattice, latest)
        return Observation(ref, evidence, allowed, hit.withheld or head.withheld)

    async def resolve(
        self,
        ctx: RequestContext,
        subject: str | tuple[str, ...],
        attribute: str,
        as_of: Instant,
        known_at: Instant,
    ) -> Resolution:
        """Resolve exact subjects at both supplied instants. Future knowledge and missing authority are refused."""
        decision = await self.policy.enforce(ctx, "catalogue.resolve", tenant_ref(ctx.tenant))
        subjects = (subject,) if isinstance(subject, str) else subject
        if (
            not isinstance(subjects, tuple)
            or not subjects
            or not all(isinstance(s, str) and s.strip() for s in subjects)
        ):
            raise InvalidValue("A catalogue query requires nonempty subject identifiers.")
        if not isinstance(attribute, str) or not attribute.strip():
            raise InvalidValue("A catalogue query requires a named attribute.")
        if not isinstance(as_of, datetime) or not isinstance(known_at, datetime):
            raise InvalidValue("A catalogue query requires two explicit instants.")
        at, known = as_utc(as_of), as_utc(known_at)
        if known > self.policy.clock.now():
            raise InvalidValue("Knowledge time cannot be later than the clock.")
        terms = tuple(sorted(set(subjects)))
        # Acquire the tenant lock for one consistent view of ACL, holding state and evidence
        # on both stores. Only the prior policy enforcement writes any records.
        async with transaction(self.policy.store, ctx) as unit:
            access = await authority(unit, ctx)
            if access.caller is None or access.address != decision.policy_epoch:
                raise PolicyDenied("Catalogue authority changed before disclosure.")
            bundle = await (await unit.security()).bundle(access.address)
            if bundle is None:
                raise StorageIntegrity("The governing classification lattice is unavailable.")
            lattice = compiled_bundle(bundle).lattice
            hits = await (await catalogue_data(unit)).applicable(terms, attribute, at, known)
            rows = [
                await self._observation(unit, access.caller, lattice, hit, terms, attribute)
                for hit in hits
            ]
            return resolve_observations(tuple(rows))
