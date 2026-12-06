"""Index the gate's published report and its evaluation coordinates in one transaction."""

from dataclasses import asdict, dataclass
from typing import Literal

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import (
    ContextBlock,
    GatePublication,
    JsonObject,
    SufficiencyReport,
    TaskSpecification,
)
from eaief.model.context_address import gate_key
from eaief.ports import SecurityUnit

from .intake import specification
from .profiles import select_profile
from .store import reference


@dataclass(frozen=True)
class PublishedGate:
    """The latest evaluated report and the current specification visible to the builder."""

    report: SufficiencyReport
    publication: GatePublication
    specification: TaskSpecification
    origin: Literal["caller", "model", "unknown"]
    current: bool


async def publish_gate(unit: SecurityUnit, task: Ref, stage: str, value: GatePublication) -> None:
    """Publish a latest pointer only when the gate appends a new report."""
    await (await unit.security()).put(
        "gate-latest", gate_key(task, stage), JsonObject(value.model_dump(mode="json"))
    )


async def latest_gate(unit: SecurityUnit, task: Ref, stage: str) -> PublishedGate | ContextBlock:
    """Read the stored gate without evaluating it or admitting a caller-supplied report."""
    state = await unit.security()
    key = gate_key(task, stage)
    raw = await state.get("gate-latest", key)
    if raw is None:
        # Pre-0008 gate records lack the specification and time-point binding. Their
        # immutable bytes remain intact; even a historically ready gate cannot be used.
        prior = await state.get("unbound-gate", key)
        if prior is not None:
            return ContextBlock.model_validate(
                {"reason": "stale", "decision": prior.unpack()["decision"]}
            )
        try:
            spec = await specification(unit, task)
        except MissingRecord:
            return ContextBlock(reason="no_report")
        modern = await state.get("specification-origin", digest(asdict(reference(spec))))
        return ContextBlock(reason="no_report" if modern else "stale")
    publication = GatePublication.model_validate_json(canonical_json(raw.unpack()))
    report = await (await unit.repository(SufficiencyReport)).get(publication.report)
    spec = await specification(unit, task)
    profile = await select_profile(unit, spec.task_type)
    origin = await state.get("specification-origin", digest(asdict(reference(spec))))
    author = origin.unpack().get("origin") if origin else None
    return PublishedGate(
        report,
        publication,
        spec,
        "model" if author == "model" else "caller" if author == "caller" else "unknown",
        report.task == task
        and report.stage == stage
        and reference(spec) == publication.specification
        and (reference(profile) if profile else None) == report.profile,
    )
