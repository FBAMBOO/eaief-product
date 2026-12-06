"""Canonical content and lineage addresses, independent of an individual projection request."""

from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref

from .tasks import ContextPackage


def lineage(task: Ref, stage: str, destination: Ref) -> str:
    """Address one task, stage and adapter lineage within its tenant."""
    return digest([task.tenant, task.id, stage, destination.id])


def content_address(package: ContextPackage) -> str:
    """Hash all model-input determinants, including tenant and ordered item bytes."""
    excluded = {
        "id",
        "revision",
        "created_at",
        "created_by",
        "digest",
        "content_digest",
        "egress_decision",
        "predecessor",
    }
    return digest(package.model_dump(mode="json", exclude=excluded))


def context_ref(package: ContextPackage) -> Ref:
    return Ref("context", package.id, package.revision, package.tenant)
