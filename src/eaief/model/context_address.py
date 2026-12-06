"""Canonical content and lineage addresses, independent of an individual projection request."""

from dataclasses import asdict

from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref

from .base import Revision
from .tasks import ContextPackage


def gate_key(task: Ref, stage: str) -> str:
    return digest([asdict(task), stage])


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


def is_legacy_context(package: ContextPackage) -> bool:
    """Recognize the historical wire form eligible for the general revision repository."""
    wire = package.model_dump(mode="json", exclude=set(Revision.model_fields))
    package_fields = {"task", "items", "tokens", "classification", "egress_decision"}
    item_fields = {
        "evidence",
        "citation",
        "text",
        "pinned",
        "untrusted",
        "classification",
        "compression",
    }
    return wire.keys() <= package_fields and all(
        item.keys() <= item_fields for item in wire["items"]
    )


def context_ref(package: ContextPackage) -> Ref:
    return Ref("context", package.id, package.revision, package.tenant)
