"""Contribute the knowledge a task's requirement profile selects to one projection (249.6).

A profile in force names publication slots. A slot selects; policy decides: every use needs a
`knowledge.use` permit for the task's principal and passes the one read path (229.25). A refused
or empty slot contributes nothing and falls back to nothing. Any other failure fails the stage.

An admitted item enters the package as the captured segments of its own witnesses, labelled with
the exact revision and the claim's subjects and predicate. The package therefore still carries only
cited text that every later read compares with its source, and each support stays recorded and
separately erasable. The label is never evidence for the gate (229.26).
"""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, PolicyDenied, SnapshotConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    Claim,
    ContextItem,
    Evidence,
    InformationObject,
    KnowledgeItem,
    KnowledgeSelector,
    SelectedKnowledge,
)
from eaief.model.context import ContextOmission
from eaief.ports import SecurityUnit
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.requirements.intake import specification
from eaief.services.requirements.profiles import IN_FORCE, select_profile
from eaief.services.requirements.store import reference
from eaief.services.retrieval.citations import evidence_segments

from .selection import Selection

if TYPE_CHECKING:
    from eaief.services.knowledge.use import Admitted, KnowledgeUse

Location = tuple[Ref, str]


@dataclass(frozen=True)
class Configured:
    """The selectors of the profile in force. A candidate chosen by fallback contributes none."""

    profile: Ref | None = None
    selectors: tuple[KnowledgeSelector, ...] = ()


@dataclass(frozen=True)
class Contribution:
    """One admitted revision with the segments it brings and where they were captured."""

    item: Ref
    claim: Claim
    segments: tuple[ContextItem, ...]
    locations: frozenset[Location]


async def configured(unit: SecurityUnit, task: Ref) -> Configured:
    try:
        spec = await specification(unit, task)
    except MissingRecord:
        return Configured()
    profile = await select_profile(unit, spec.task_type)
    if profile is None or profile.lifecycle_status not in IN_FORCE:
        return Configured()
    return Configured(reference(profile), profile.knowledge)


async def locations(unit: SecurityUnit, selectors: tuple[KnowledgeSelector, ...]) -> set[Location]:
    """Where the selected items' witnesses live, for the source checks made outside the writer."""
    data = await knowledge_data(unit)
    items = await unit.repository(KnowledgeItem)
    evidence = await unit.repository(Evidence)
    objects = await unit.repository(InformationObject)
    found = set()
    for selector in selectors:
        slot = await data.active(selector.scope, selector.series)
        if slot is None:
            continue
        for key in (await items.get(slot)).evidence:
            origin = (await objects.get((await evidence.get(key)).object_ref)).provenance
            found.add((origin.source, origin.locator))
    return found


async def _segments(
    unit: SecurityUnit, ctx: RequestContext, admitted: "Admitted", at: datetime, known: datetime
) -> tuple[tuple[ContextItem, ...], frozenset[Location]]:
    from eaief.services.knowledge.use import UseRefused

    found: list[ContextItem] = []
    places = set()
    for key in admitted.item.evidence:
        try:
            cited = await evidence_segments(unit, ctx, key, at, known)
        except MissingRecord as lost:
            raise UseRefused("evidence-unavailable", str(lost)) from None
        origin = cited.witness.obj.provenance
        places.add((origin.source, origin.locator))
        found.extend(cited.items)
    return tuple(found), frozenset(places)


async def contribute(
    use: "KnowledgeUse",
    ctx: RequestContext,
    task: Ref,
    selector: KnowledgeSelector,
    at: datetime,
    known: datetime,
    checked: Mapping[Location, Ref | None],
) -> tuple[SelectedKnowledge, Contribution | None]:
    """Use one slot for the task. `checked` holds each location's live head, None if it failed."""
    from eaief.services.knowledge.records import ref
    from eaief.services.knowledge.use import UseRefused

    found: Contribution | None = None

    async def bring(unit: SecurityUnit, admitted: "Admitted") -> None:
        nonlocal found
        segments, places = await _segments(unit, ctx, admitted, at, known)
        if not places <= checked.keys():
            raise SnapshotConflict("Selected knowledge changed during source verification.")
        if not segments or any(checked[place] is None for place in places):
            raise UseRefused("evidence-unavailable", "Evidence is no longer available.")
        found = Contribution(ref(admitted.item), admitted.claim, segments, places)

    try:
        admitted = await use.use(ctx, task, selector.scope, selector.series, bring)
    except PolicyDenied as denial:
        decision = (
            Ref("policy_decision", denial.decision, 1, ctx.tenant) if denial.decision else None
        )
        return SelectedKnowledge(
            selector=selector, outcome="refused", reason="policy-denied", decision=decision
        ), None
    except UseRefused as refusal:
        return SelectedKnowledge(selector=selector, outcome="refused", reason=refusal.reason), None
    except MissingRecord:
        return SelectedKnowledge(
            selector=selector, outcome="refused", reason="record-unavailable"
        ), None
    if admitted is None or found is None:
        return SelectedKnowledge(selector=selector, outcome="empty"), None
    return SelectedKnowledge(selector=selector, outcome="used", item=found.item), found


async def require_unchanged(
    unit: SecurityUnit,
    use: "KnowledgeUse",
    ctx: RequestContext,
    epoch: str,
    contributions: tuple[Contribution, ...],
    at: datetime,
    known: datetime,
) -> None:
    """Admit each contribution again in the transaction that publishes the package."""
    from eaief.services.knowledge.use import admit

    for contribution in contributions:
        try:
            admitted = await admit(
                unit, ctx, epoch, contribution.item, use.policy.clock.now(), use.rules
            )
            current = await _segments(unit, ctx, admitted, at, known)
        except MissingRecord:
            raise SnapshotConflict("Selected knowledge changed before publication.") from None
        if current != (contribution.segments, contribution.locations):
            raise SnapshotConflict("Selected knowledge changed before publication.")


async def redeem(
    use: "KnowledgeUse", ctx: RequestContext, task: Ref, rows: tuple[SelectedKnowledge, ...]
) -> None:
    """A stored projection returns only while each item it used is admitted at that revision."""
    from eaief.services.knowledge.records import ref

    for row in rows:
        if row.item is None:
            continue
        expected = row.item

        async def same(unit: SecurityUnit, admitted: "Admitted", wanted: Ref = expected) -> None:
            if ref(admitted.item) != wanted:
                raise MissingRecord("Context unavailable.")

        try:
            admitted = await use.use(ctx, task, row.selector.scope, row.selector.series, same)
        except (MissingRecord, PolicyDenied):
            admitted = None
        if admitted is None:
            raise MissingRecord("Context unavailable.")


def _labelled(item: ContextItem, contribution: Contribution, projected: bool) -> ContextItem:
    fields: dict[str, JsonValue] = {"knowledge": asdict(contribution.item)}
    if projected:
        fields |= {
            "subjects": list(contribution.claim.subjects),
            "predicate": contribution.claim.predicate,
        }
    return ContextItem.model_validate_json(canonical_json(item.model_dump(mode="json") | fields))


def merge(
    selection: Selection, contributions: tuple[Contribution, ...], allowed: frozenset[str] | None
) -> Selection:
    """Add each contribution's segments. A segment the gate selected keeps its place and gains
    the label; the first selector's label stands when two items rest on one segment.

    The claim behind a label rests on every support, so an item with a support above the
    destination's ceiling brings nothing: neither its other segments nor its label.
    """
    items = {(item.evidence, item.locator): item for item in selection.items}
    omitted: dict[tuple[Ref, str | None], ContextOmission] = {}
    for contribution in contributions:
        if allowed is not None and any(
            segment.classification not in allowed for segment in contribution.segments
        ):
            for segment in contribution.segments:
                omitted[segment.evidence, segment.locator] = ContextOmission(
                    evidence=segment.evidence, locator=segment.locator, reason="classification"
                )
            continue
        for segment in contribution.segments:
            address = segment.evidence, segment.locator
            present = items.get(address)
            if present is None:
                items[address] = _labelled(segment, contribution, True)
            elif present.knowledge is None:
                items[address] = _labelled(present, contribution, False)
    return replace(
        selection,
        items=tuple(items.values()),
        omissions=(
            *selection.omissions,
            *(row for address, row in omitted.items() if address not in items),
        ),
    )
