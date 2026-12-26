"""Witness integrity, temporal applicability and disclosure from one answering transaction."""

from dataclasses import dataclass
from datetime import datetime

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import PolicyDenied, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import Evidence, InformationObject
from eaief.model.object_access import Audience as Audience
from eaief.model.object_access import readable as readable
from eaief.model.policy import compiled_bundle
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import EvidenceHit
from eaief.ports.source_storage import source_data
from eaief.services.policy.enforcement import authority
from eaief.services.sources.objects import admitted, object_head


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


@dataclass(frozen=True)
class Observation:
    ref: Ref
    evidence: Evidence
    readable: bool
    withheld: bool
    # The source object was deleted after the witness was derived (229.36): every read withholds
    # it at once, before the derivation pass closes the witness.
    deleted: bool = False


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
    # A witness on a revision that a withdrawal followed stays withheld after a re-admission at
    # the same locator: the rule fetch applies (239.3, finding A).
    gone = head.object_ref != e.object_ref and not await admitted(unit, e.object_ref)
    return Observation(
        ref, e, allowed, hit.withheld or head.withheld or head.deleted or gone, head.deleted
    )


@dataclass(frozen=True)
class BoundWitness:
    """A disclosed catalogue record and the WP-07 locator prefix of its bound conclusion."""

    evidence: Evidence
    obj: InformationObject
    locator: str
    superseded: bool


async def bound_witness(
    unit: SecurityUnit, view: Audience, ref: Ref, known_at: datetime
) -> BoundWitness:
    """Resolve just this witness and its governed binding at the requested knowledge time."""
    from eaief.kernel.canonical import canonical_json
    from eaief.kernel.errors import MissingRecord
    from eaief.ports.catalogue_storage import catalogue_data
    from eaief.services.catalog.bindings import Binding

    data = await catalogue_data(unit)
    seen = await observation(unit, view, await data.witness_hit(ref.id))
    evidence = seen.evidence
    if seen.ref == ref and seen.readable and seen.deleted:
        # The refusal knowledge gives for a deleted object, now given before the derivation pass.
        raise MissingRecord("Evidence is no longer available.")
    if (
        seen.ref != ref
        or not seen.readable
        or seen.withheld
        or evidence.validity.recorded_at > known_at
    ):
        raise MissingRecord("Witness unavailable.")
    repo = await unit.repository(Evidence)
    closing = (await repo.history(ref.id))[-1].validity.superseded_at
    obj = await (await unit.repository(InformationObject)).get(evidence.object_ref)
    declaration = await data.witness_binding(ref.id)
    if declaration is None:
        raise MissingRecord("Witness binding unavailable.")
    binding = Binding.model_validate_json(canonical_json(declaration.unpack()))
    prefix = obj.provenance.locator
    if evidence.locator == prefix:
        path = ""
    elif evidence.locator.startswith(prefix + "#/"):
        path = evidence.locator[len(prefix) + 1 :]
    else:
        raise StorageIntegrity("The witness does not identify its bound source member.")
    return BoundWitness(
        evidence,
        obj,
        "json:" + path + "/" + binding.conclusion,
        closing is not None and closing <= known_at,
    )
