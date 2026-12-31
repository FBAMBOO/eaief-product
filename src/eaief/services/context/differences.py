"""Persist the position and disposition of each versioned segment without copying its text."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Literal

from pydantic import TypeAdapter

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import ContextDiff, EmbeddingSegment, InformationObject, JsonObject
from eaief.model.context import ContextItemState, ContextOmission
from eaief.ports import SecurityUnit
from eaief.ports.context_storage import StoredContext, StoredSegment, context_data
from eaief.services.policy import Enforcement
from eaief.services.retrieval.embedding import read_embedding_segments

from .inspection import PackageView

Class = Literal["retention", "replacement", "invalidation", "removal", "addition"]


@dataclass(frozen=True)
class Change:
    kind: Literal["retention", "invalidation", "removal", "addition"]
    before: int | None
    after: int | None
    reason: str | None = None


@dataclass(frozen=True)
class Replacement:
    before: int
    after: int
    replacement_kind: Literal["revision", "text", "knowledge"]
    evidence: Ref
    locator: str
    before_steps: tuple[str, ...]
    after_steps: tuple[str, ...]
    before_pinned: bool
    after_pinned: bool
    successor: Ref | None = None
    kind: Literal["replacement"] = "replacement"


@dataclass(frozen=True)
class WithheldChange:
    state: Literal["withheld"] = "withheld"


@dataclass(frozen=True)
class DiffView:
    previous: PackageView
    current: PackageView
    changes: tuple[Change | Replacement | WithheldChange, ...]


def _relabelled(before: StoredSegment, after: StoredSegment) -> bool:
    """Whether the same cited text stands under another knowledge revision, or under none now."""
    return (
        before.item is not None
        and after.item is not None
        and before.item.knowledge != after.item.knowledge
    )


def classify(
    old: tuple[StoredSegment, ...],
    new: tuple[StoredSegment, ...],
    invalid: Mapping[int, str],
    omissions: Mapping[tuple[Ref, str | None], str],
) -> tuple[Change | Replacement, ...]:
    """Match exact segment identities first, then pair revisions at the same evidence locator."""

    def replacement(
        i: int, j: int, kind: Literal["text", "revision", "knowledge"], successor: Ref | None = None
    ) -> Replacement:
        before, after = old[i], new[j]
        return Replacement(
            before=i,
            after=j,
            replacement_kind=kind,
            evidence=before.evidence,
            locator=before.locator,
            before_steps=before.compression,
            after_steps=after.compression,
            before_pinned=before.pinned,
            after_pinned=after.pinned,
            successor=successor,
        )

    remaining = {(s.evidence, s.locator): n for n, s in enumerate(new)}
    changes: list[Change | Replacement] = []
    unmatched = []
    for i, item in enumerate(old):
        j = remaining.pop((item.evidence, item.locator), None)
        if j is None:
            unmatched.append((i, item))
        elif item.text_digest != new[j].text_digest:
            changes.append(replacement(i, j, "text"))
        elif _relabelled(item, new[j]):
            changes.append(replacement(i, j, "knowledge"))
        else:
            changes.append(Change("retention", i, j))
    by_locator: dict[tuple[str, str], list[int]] = defaultdict(list)
    for j in remaining.values():
        by_locator[new[j].evidence.id, new[j].locator].append(j)
    paired = set()
    for i, item in unmatched:
        candidates = by_locator[item.evidence.id, item.locator]
        if candidates:
            j = candidates.pop(0)
            changes.append(replacement(i, j, "revision", new[j].evidence))
            paired.add(j)
        elif i in invalid:
            changes.append(Change("invalidation", i, None, invalid[i]))
        else:
            reason = omissions.get(
                (item.evidence, item.locator), omissions.get((item.evidence, None), "not_selected")
            )
            changes.append(Change("removal", i, None, reason))
    changes.sort(key=lambda change: change.before if change.before is not None else len(old))
    changes.extend(Change("addition", None, j) for j in remaining.values() if j not in paired)
    return tuple(changes)


def _key(previous: Ref, current: Ref) -> str:
    return digest([asdict(previous), asdict(current)])


async def _invalidations(
    unit: SecurityUnit,
    ctx: RequestContext,
    previous: StoredContext,
    current: StoredContext,
    unavailable: frozenset[tuple[Ref, str]],
) -> dict[int, str]:
    state = await unit.security()
    objects = await unit.repository(InformationObject)
    covered = {(s.evidence.id, s.locator) for s in current.segments}
    result = {}
    for pos, seg in enumerate(previous.segments):
        if (seg.evidence.id, seg.locator) in covered:
            continue
        obj = await objects.get(seg.object_ref)
        for cause in (seg.evidence, seg.object_ref, obj.provenance.source):
            key = digest([asdict(previous.reference), cause.kind, cause.id])
            reason = await state.get("context-invalid-cause", key)
            if reason:
                result[pos] = str(reason.unpack()["reason"])
                break
        else:
            part = EmbeddingSegment(object_ref=seg.object_ref, locator=seg.locator)
            (value,) = await read_embedding_segments(unit, ctx, (part,))
            if value is None or (obj.provenance.source, obj.provenance.locator) in unavailable:
                result[pos] = "unreadable"
    return result


async def save_comparison(
    unit: SecurityUnit,
    policy: Enforcement,
    ctx: RequestContext,
    old: StoredContext,
    new: StoredContext,
    unavailable: frozenset[tuple[Ref, str]],
) -> None:
    state = await unit.security()
    key = _key(old.reference, new.reference)
    if await state.get("context-comparison", key) is not None:
        return
    raw = new.header.unpack().get("omissions", [])
    omissions = TypeAdapter(tuple[ContextOmission, ...]).validate_json(canonical_json(raw))
    omitted = {
        (entry.evidence, entry.locator): entry.reason for entry in omissions if entry.evidence
    }
    invalid = await _invalidations(unit, ctx, old, new, unavailable)
    changes = classify(old.segments, new.segments, invalid, omitted)

    def left(kind: Class) -> tuple[Ref, ...]:
        return tuple(
            old.segments[c.before].evidence
            for c in changes
            if c.kind == kind and c.before is not None
        )

    record = ContextDiff(
        tenant=ctx.tenant,
        id=policy.ids.new("dif"),
        revision=1,
        created_at=policy.clock.now(),
        created_by=ctx.principal,
        previous=old.reference,
        current=new.reference,
        additions=tuple(
            new.segments[c.after].evidence
            for c in changes
            if c.kind == "addition" and c.after is not None
        ),
        retentions=left("retention"),
        removals=left("removal"),
        invalidations=left("invalidation"),
        replacements=tuple(
            (old.segments[c.before].evidence, new.segments[c.after].evidence)
            for c in changes
            if c.kind == "replacement" and c.before is not None and c.after is not None
        ),
    )
    await (await unit.repository(ContextDiff)).append(record, 0)
    # The bundle binds the immutable revision to locators via their original positions.
    envelope = JsonObject(
        {
            "record": asdict(Ref("other_registered", record.id, 1, ctx.tenant)),
            "digest": record.digest,
            "positions": [asdict(c) for c in changes],
        }
    )
    address = digest(envelope.unpack())
    await state.put("context-diff-details", address, envelope)
    await state.put("context-comparison", key, JsonObject({"address": address}))


async def record_versions(
    unit: SecurityUnit,
    policy: Enforcement,
    ctx: RequestContext,
    ref: Ref,
    task: Ref,
    unavailable: frozenset[tuple[Ref, str]],
) -> None:
    data = await context_data(unit)
    latest = await data.snapshot(ref)
    for other in await data.versions(task):
        previous = latest if other == ref else await data.snapshot(other)
        await save_comparison(unit, policy, ctx, previous, latest, unavailable)
        if other != ref:
            await save_comparison(unit, policy, ctx, latest, previous, frozenset())


async def read_changes(
    unit: SecurityUnit, previous: Ref, current: Ref
) -> tuple[Change | Replacement, ...]:
    state = await unit.security()
    stored = await state.get("context-comparison", _key(previous, current))
    if stored is None:
        raise MissingRecord("Stored comparison unavailable.")
    link = stored.unpack()
    address = str(link["address"])
    detail = await state.get("context-diff-details", address)
    if detail is None or digest(detail.unpack()) != address:
        raise StorageIntegrity("The stored comparison failed verification.")
    envelope = detail.unpack()
    record_ref = TypeAdapter(Ref).validate_json(canonical_json(envelope["record"]))
    record = await (await unit.repository(ContextDiff)).get(record_ref)
    if (record.previous, record.current, record.digest) != (previous, current, envelope["digest"]):
        raise StorageIntegrity("The stored comparison does not match its versions.")
    return TypeAdapter(tuple[Change | Replacement, ...]).validate_json(
        canonical_json(envelope["positions"])
    )


def disclose(
    previous: PackageView, current: PackageView, changes: tuple[Change | Replacement, ...]
) -> DiffView:
    def visible(view: PackageView, position: int | None) -> bool:
        if position is None:
            return True
        item = view.items[position]
        return not isinstance(item, ContextItemState) or item.state != "withheld"

    entries: list[Change | Replacement | WithheldChange] = []
    for change in changes:
        if visible(previous, change.before) and visible(current, change.after):
            entries.append(change)
        else:
            entries.append(WithheldChange())
    return DiffView(previous, current, tuple(entries))
