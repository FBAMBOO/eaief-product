"""Witness integrity, temporal applicability and disclosure from one answering transaction."""

from dataclasses import dataclass
from datetime import datetime

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import PolicyDenied, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import Evidence, InformationObject
from eaief.model.policy import Lattice, compiled_bundle
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import EvidenceHit
from eaief.ports.source_storage import source_data
from eaief.services.policy.enforcement import authority
from eaief.services.sources.objects import object_head


@dataclass(frozen=True)
class Audience:
    caller: RequestContext
    lattice: Lattice


async def audience(unit: SecurityUnit, ctx: RequestContext, epoch: str | None = None) -> Audience:
    current = await authority(unit, ctx)
    if (
        current.caller is None
        or current.address is None
        or (epoch is not None and current.address != epoch)
    ):
        raise PolicyDenied("Catalogue authority changed before disclosure.")
    bundle = await (await unit.security()).bundle(current.address)
    if bundle is None:
        raise StorageIntegrity("The governing classification lattice is unavailable.")
    return Audience(current.caller, compiled_bundle(bundle).lattice)


def readable(view: Audience, obj: InformationObject) -> bool:
    clearance = view.caller.attributes.get("clearance", "public")
    levels = view.lattice.lower
    return (
        isinstance(clearance, str)
        and obj.classification in levels
        and obj.classification in levels.get(clearance, frozenset())
        and (not obj.acl or not {view.caller.principal, *view.caller.roles}.isdisjoint(obj.acl))
    )


@dataclass(frozen=True)
class Observation:
    ref: Ref
    evidence: Evidence
    readable: bool
    withheld: bool


def authorized(evidence: Evidence) -> bool:
    return evidence.predicate in evidence.authority.predicates and set(evidence.subjects) <= set(
        evidence.authority.subjects
    )


def in_span(start: datetime, end: datetime | None, at: datetime) -> bool:
    return start <= at and (end is None or at < end)


async def observation(unit: SecurityUnit, view: Audience, hit: EvidenceHit) -> Observation:
    ref = Ref("evidence", hit.identifier, 1, view.caller.tenant)
    e = await (await unit.repository(Evidence)).get(ref)
    objects = await unit.repository(InformationObject)
    obj = await objects.get(e.object_ref)
    prov = obj.provenance
    head = await object_head(await source_data(unit), prov.source, prov.locator)
    if head is None or head.object_ref.id != obj.id:
        raise StorageIntegrity("A catalogue witness has no matching source object head.")
    allowed = readable(view, obj)
    if allowed and head.object_ref != e.object_ref:
        allowed = readable(view, await objects.get(head.object_ref))
    return Observation(ref, e, allowed, hit.withheld or head.withheld)
