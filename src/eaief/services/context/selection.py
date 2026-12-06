"""Select only the witnesses and disclosures bound by the gate in this reader's snapshot."""

from dataclasses import dataclass
from typing import cast

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import ContextBlock, ContextItem, Gap, ProjectContext
from eaief.model.context import ContextConflict, ContextGap, ContextOmission
from eaief.model.information import Classification
from eaief.ports import SecurityUnit
from eaief.services.catalog.witnesses import audience
from eaief.services.requirements.publication import PublishedGate, latest_gate
from eaief.services.retrieval.citations import evidence_segments


@dataclass(frozen=True)
class Selection:
    gate: PublishedGate
    items: tuple[ContextItem, ...]
    gaps: tuple[ContextGap, ...]
    conflicts: tuple[ContextConflict, ...]
    omissions: tuple[ContextOmission, ...]
    sources: tuple[tuple[Ref, str], ...]
    classification: Classification


def ref_order(ref: Ref) -> tuple[str, int]:
    return ref.id, ref.revision


async def select(
    unit: SecurityUnit,
    ctx: RequestContext,
    command: ProjectContext,
    unavailable: frozenset[tuple[Ref, str]] | None = None,
    allowed: frozenset[str] | None = None,
) -> Selection | ContextBlock:
    gate = await latest_gate(unit, command.task, command.stage)
    if isinstance(gate, ContextBlock):
        return gate
    report, publication = gate.report, gate.publication
    if not gate.current:
        return ContextBlock(reason="stale", decision=report.decision)
    if report.decision not in ("ready", "conditional", "not_applicable"):
        return ContextBlock(reason="decision", decision=report.decision)
    gaps: list[ContextGap] = []
    conflicts: list[ContextConflict] = []
    hard: set[Ref] = set()
    sides: set[Ref] = set()
    seen = set(report.evidence)
    subjects_by_ref: dict[Ref, tuple[str, ...]] = {}
    for assessment in sorted(report.assessments, key=lambda a: ref_order(a.requirement)):
        seen.update(assessment.evidence)
        if assessment.hard and assessment.state == "satisfied":
            hard.update(assessment.evidence)
        for ref in (*assessment.evidence, *assessment.conflict_sides):
            if assessment.subjects:
                subjects_by_ref[ref] = assessment.subjects
        if assessment.gap:
            gap = await (await unit.repository(Gap)).get(assessment.gap)
            if gap.task != command.task or gap.requirement != assessment.requirement:
                raise StorageIntegrity("The stored gap does not belong to its assessment.")
            gaps.append(
                ContextGap(
                    gap=assessment.gap,
                    requirement=gap.requirement,
                    reason=gap.reason,
                    subjects=assessment.subjects or gate.specification.subjects,
                )
            )
            if gap.reason == "conflicting":
                group = tuple(sorted(set(assessment.conflict_sides), key=ref_order))
                if len(group) < 2:
                    return ContextBlock(reason="stale", decision=report.decision)
                conflicts.append(ContextConflict(requirement=assessment.requirement, sides=group))
                sides.update(group)
    if (
        set(report.gaps) != {g.gap for g in gaps}
        or tuple(v.text for v in publication.condition_details) != report.conditions
    ):
        return ContextBlock(reason="stale", decision=report.decision)
    items: list[ContextItem] = []
    omitted: list[ContextOmission] = []
    sources: set[tuple[Ref, str]] = set()
    pending: set[Ref] = set()
    for ref in sorted(seen | sides, key=ref_order):
        reason = None
        visible_to_destination = False
        try:
            captured = await evidence_segments(
                unit, ctx, ref, publication.as_of, publication.known_at
            )
            bound = captured.witness
            visible_to_destination = allowed is None or captured.classification in allowed
            source = (bound.obj.provenance.source, bound.obj.provenance.locator)
            if unavailable is not None and source in unavailable:
                raise MissingRecord("Source locator unavailable.")
            sources.add(source)
            segments = captured.items
            if ref not in sides and any(
                s in ("withdrawn", "revoked", "superseded", "expired") for s in captured.standing
            ):
                reason = "not_in_force"
            elif captured.blank_locators:
                if unavailable is None and not segments:
                    pending.add(ref)
                    continue
                if not segments and ref in hard:
                    return ContextBlock(reason="blank_text", decision=report.decision)
                omitted.extend(
                    ContextOmission(
                        evidence=ref, locator=loc, reason="blank", visible=visible_to_destination
                    )
                    for loc in captured.blank_locators
                )
        except MissingRecord:
            reason = "unavailable"
        if reason is not None:
            if ref in hard:
                return ContextBlock(reason="stale", decision=report.decision)
            omitted.append(
                ContextOmission(
                    evidence=None if reason == "unavailable" else ref,
                    visible=reason == "unavailable" or visible_to_destination,
                    reason="not_in_force" if reason == "not_in_force" else "unavailable",
                )
            )
            continue
        for item in segments:
            fields = item.model_dump(mode="json")
            fields.update(
                kind="conflict" if ref in sides else "evidence", pinned=ref in hard or ref in sides
            )
            if (subjects := subjects_by_ref.get(ref)) and set(subjects) == set(item.subjects):
                fields["subjects"] = subjects
            items.append(ContextItem.model_validate_json(canonical_json(fields)))
    readable = pending | {item.evidence for item in items if item.kind == "conflict"}
    visible_conflicts = []
    for group_record in conflicts:
        visible = tuple(ref for ref in group_record.sides if ref in readable)
        if len(visible) < 2:
            return ContextBlock(reason="stale", decision=report.decision)
        visible_conflicts.append(
            ContextConflict(requirement=group_record.requirement, sides=visible)
        )
    items.sort(
        key=lambda i: (
            not i.pinned,
            i.kind != "conflict",
            i.evidence.id,
            i.evidence.revision,
            i.locator or "",
        )
    )
    view = await audience(unit, ctx)
    return Selection(
        gate,
        tuple(items),
        tuple(gaps),
        tuple(visible_conflicts),
        tuple(omitted),
        tuple(sorted(sources, key=lambda s: (ref_order(s[0]), s[1]))),
        cast(Classification, view.lattice.default),
    )
