"""Expose the effective destination ceiling from the same bundle that decides egress."""

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model.policy import Lattice, compiled_bundle
from eaief.ports import SecurityUnit

from .enforcement import authority


async def destination_levels(
    unit: SecurityUnit, caller: RequestContext, resource: Ref
) -> tuple[Lattice, frozenset[str] | None]:
    snapshot = await authority(unit, caller)
    if snapshot.address is None or snapshot.caller is None or resource.tenant != caller.tenant:
        raise PolicyDenied()
    bundle = compiled_bundle(await (await unit.security()).bundle(snapshot.address))
    ceiling = bundle.destinations.get(resource.id)
    return bundle.lattice, bundle.lattice.lower[
        ceiling
    ] if ceiling and resource.kind == "other_registered" else None
