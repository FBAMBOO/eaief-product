"""Catalogue resolutions and directed relation paths in the retrieval transaction's snapshot."""

from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from time import monotonic
from typing import Literal

from eaief.kernel.errors import InvalidValue, MissingRecord, OperationTimeout
from eaief.kernel.refs import Ref
from eaief.model import InformationObject, JsonObject, RetrievalPlan
from eaief.model.base import Instant, Text, Value
from eaief.model.object_access import Audience
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import catalogue_data
from eaief.ports.index_storage import index_data
from eaief.services.catalog.resolution import Answer, Snapshot, directed_candidates
from eaief.services.catalog.results import ordered

from .citations import current_object


class CatalogueQuery(Value):
    subjects: tuple[Text, ...]
    predicate: Text
    known_at: Instant


@dataclass(frozen=True)
class StructuredResult:
    source: Ref
    method: Literal["catalogue", "relation"]
    evidence: tuple[Ref, ...]
    details: JsonObject
    found: bool


def check_time(deadline: float) -> None:
    if monotonic() >= deadline:
        raise OperationTimeout("The retrieval deadline expired.")


async def selected_source(
    answer: Answer,
    plan: RetrievalPlan,
    witnesses: tuple[Ref, ...],
    eligible: Callable[[InformationObject], Awaitable[bool]] | None,
) -> Ref | None:
    """All witnesses must be readable and inside the declared source scope before disclosure."""
    result = None
    assert plan.as_of is not None
    for ref in witnesses:
        observation = await answer.observe(ref)
        if not observation.readable or observation.withheld:
            return None
        try:
            obj, _ = await current_object(
                answer.unit,
                answer.view,
                observation.evidence.object_ref,
                plan.sources,
                plan.history,
                plan.as_of,
            )
        except MissingRecord:
            return None
        if eligible is not None and not await eligible(obj):
            return None
        if result is None:
            result = obj.provenance.source
    return result or plan.sources[0]


async def structured_results(
    unit: SecurityUnit,
    view: Audience,
    plan: RetrievalPlan,
    query: CatalogueQuery,
    latest: datetime,
    deadline: float,
    method: Literal["catalogue", "relation"],
    limit: int,
    eligible: Callable[[InformationObject], Awaitable[bool]] | None = None,
    per_source_limit: int | None = None,
) -> tuple[StructuredResult, ...]:
    projection = await index_data(unit)
    async with projection.bounded_read(deadline):
        return await _structured_results(
            unit, view, plan, query, latest, deadline, method, limit, eligible, per_source_limit
        )


async def _structured_results(
    unit: SecurityUnit,
    view: Audience,
    plan: RetrievalPlan,
    query: CatalogueQuery,
    latest: datetime,
    deadline: float,
    method: Literal["catalogue", "relation"],
    limit: int,
    eligible: Callable[[InformationObject], Awaitable[bool]] | None = None,
    per_source_limit: int | None = None,
) -> tuple[StructuredResult, ...]:
    assert plan.as_of is not None
    data = await catalogue_data(unit)
    snapshot = Snapshot(unit, data, view, latest)
    answer = await snapshot.at(plan.as_of, query.known_at)
    check_time(deadline)
    if method == "catalogue":
        result = await answer.resolve(query.subjects, query.predicate)
        source = await selected_source(answer, plan, result.witnesses, eligible)
        if source is None:
            return ()
        return (
            StructuredResult(
                source,
                method,
                result.witnesses,
                JsonObject({"resolution": result.model_dump(mode="json")}),
                result.kind != "unknown",
            ),
        )
    if len(query.subjects) != 1:
        raise InvalidValue("Relation expansion requires one starting subject.")
    pending: deque[tuple[str, tuple[Ref, ...], tuple[Ref, ...]]] = deque(
        [(query.subjects[0], (), ())]
    )
    expanded: set[str] = set()
    reached: set[Ref] = set()
    result_rows: list[StructuredResult] = []
    counts: dict[Ref, int] = {}
    while pending and len(result_rows) < limit:
        check_time(deadline)
        subject, prior_path, prior_witnesses = pending.popleft()
        if subject in expanded or len(prior_path) >= plan.expansion_depth:
            continue
        expanded.add(subject)
        _, _, links = await directed_candidates(answer, subject, query.predicate)
        for marker, dependencies in links:
            if marker.relation in reached:
                continue
            witnesses = ordered((*prior_witnesses, *dependencies))
            source = await selected_source(answer, plan, witnesses, eligible)
            if source is None or counts.get(source, 0) >= (
                per_source_limit or plan.per_source_limit
            ):
                continue
            reached.add(marker.relation)
            path = (*prior_path, marker.relation)
            details = JsonObject(
                {
                    "relation_path": [asdict(ref) for ref in path],
                    "subject": subject,
                    "target": marker.subjects[-1],
                }
            )
            result_rows.append(StructuredResult(source, method, witnesses, details, True))
            counts[source] = counts.get(source, 0) + 1
            pending.append((marker.subjects[-1], path, witnesses))
            if len(result_rows) == limit:
                break
    check_time(deadline)
    return tuple(result_rows)
