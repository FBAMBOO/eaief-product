"""Render and redeem a verification input from one original observation and captured segments."""

from typing import TYPE_CHECKING, Literal

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, SnapshotConflict
from eaief.kernel.refs import Ref
from eaief.model import ContextPackage, JsonObject, ModelObservation, StrategyVersion
from eaief.model.base import Value
from eaief.model.verification import CitationQuestion
from eaief.ports import SecurityUnit, UnitOfWork, transaction
from eaief.ports.context_call import PreparedContext

from .render import FORMAT, render_citation

if TYPE_CHECKING:
    from .service import ContextService

CITATION_FORMAT = StrategyVersion(name="eaief.citation-entailment", version="1")


class CitationVerdict(Value):
    verdict: Literal["supports", "does not support", "cannot tell"]


def render_question(
    question: CitationQuestion, package: ContextPackage, observation: ModelObservation
) -> str:
    if (observation.id, observation.tenant, observation.revision) != (
        question.observation.id,
        question.observation.tenant,
        question.observation.revision,
    ) or observation.output is None:
        raise MissingRecord("Verification input unavailable.")
    raw = observation.output.encode()
    start, end = question.span.start, question.span.end
    if end <= start or end > len(raw):
        raise InvalidValue("The claim span is outside its observation.")
    try:
        claim = raw[start:end].decode()
    except UnicodeDecodeError:
        raise InvalidValue("The claim span divides a UTF-8 character.") from None
    captured = {(item.evidence, item.locator): item for item in package.items}
    try:
        items = [captured[segment.evidence, segment.locator] for segment in question.segments]
    except KeyError:
        raise MissingRecord("The cited segment is unavailable.") from None
    return render_citation(claim, items)


async def prepare_citation(
    service: "ContextService",
    ctx: RequestContext,
    task: Ref,
    stage: str,
    reference: Ref,
    question: CitationQuestion,
) -> PreparedContext:
    collect = await service.inspector.prepare_assessment(ctx, task, question.observation)

    async def read(unit: UnitOfWork) -> tuple[str, str]:
        if not isinstance(unit, SecurityUnit):
            raise InvalidValue("Verification requires governed storage.")
        source = await collect(unit)
        p = source.package
        if (
            p is None
            or source.view.invalidated
            or p.stage != stage
            or p.purpose != ctx.purpose
            or source.view.reference != reference
            or source.model_input.render_format != FORMAT
        ):
            raise MissingRecord("Verification input unavailable.")
        return render_question(question, p, source.observation), p.classification

    async with transaction(service.policy.store, ctx, write=False) as reader:
        text, classification = await read(reader)

    async def verify(unit: UnitOfWork) -> None:
        if (await read(unit)) != (text, classification):
            raise SnapshotConflict("The admitted verification input changed.")

    fmt = StrategyVersion(
        name=CITATION_FORMAT.name,
        version=CITATION_FORMAT.version,
        settings=JsonObject(question.model_dump(mode="json")),
    )
    return PreparedContext(
        text, classification, fmt, verify, JsonObject(CitationVerdict.model_json_schema())
    )
