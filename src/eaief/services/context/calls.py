"""Redeem and recheck a stored context before the adapter opens a connection."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Literal

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    SnapshotConflict,
    StorageIntegrity,
)
from eaief.kernel.refs import Ref
from eaief.model import ModelInputRecord, PolicyDecision
from eaief.model.context import ContextItemState
from eaief.model.context_wire import restore_wire
from eaief.model.verification import CitationQuestion
from eaief.ports import SecurityUnit, UnitOfWork
from eaief.ports.context_call import PreparedContext
from eaief.ports.context_storage import context_data
from eaief.ports.source_manifest import byte_address
from eaief.services.policy.enforcement import authority
from eaief.services.requirements import Requirements
from eaief.services.requirements.intake import require_task
from eaief.services.sources.registry import Sources
from eaief.services.task_knowledge import require_current

from .inspection import ContextInspector
from .publication import ContextDestination
from .render import FORMAT, render_package
from .replay import readable_segments, replay


async def prepare(
    requirements: Requirements,
    destinations: Mapping[Ref, ContextDestination],
    ctx: RequestContext,
    task: Ref,
    stage: str,
    adapter: Ref,
    reference: Ref,
    resource: Ref,
    model: str,
) -> PreparedContext:
    require_task(ctx, task)
    destination = destinations.get(adapter)
    if (
        reference.tenant != ctx.tenant
        or adapter.tenant != ctx.tenant
        or destination is None
        or resource != destination.resource
        or model != destination.model
    ):
        raise MissingRecord("Context unavailable for this destination.")
    await requirements.policy.enforce(ctx, "context.read", task)
    async with requirements.writes.authorised(ctx, "context.read", reference, write=False) as (
        unit,
        _,
    ):
        stamp = (await authority(unit, ctx)).stamp
        data = await context_data(unit)
        if await data.erased(reference):
            raise MissingRecord("The package contains erased evidence.")
        package = await data.get(reference)
        if package.task != task:
            raise PolicyDenied("The package was built for a different task.")
        if package.stage != stage:
            raise PolicyDenied("The package was built for a different stage.")
        if package.destination != adapter or package.egress_resource != resource:
            raise PolicyDenied("The package was built for a different destination.")
        if package.model_name != model or package.output_schema != destination.output_schema:
            raise PolicyDenied("The package needs a new projection for this model configuration.")
        if package.purpose != ctx.purpose:
            raise PolicyDenied("The package was built for a different purpose.")
        if package.policy_revision != stamp[0]:
            raise PolicyDenied("The package was built under an earlier policy revision.")
        decision = await (await unit.repository(PolicyDecision)).get(package.egress_decision)
        if (
            decision.effect != "permit"
            or decision.action != "egress.model"
            or decision.resource != resource
            or decision.policy_epoch != package.policy_revision
        ):
            raise PolicyDenied("The stored projection has no valid egress decision.")
        locators = await readable_segments(unit, ctx, package)
    heads = set()
    if locators:
        access = await requirements.policy.enforce(
            ctx, "retrieval.query", reference, supported=frozenset({"verify_acl"})
        )
        for src, locator in locators:
            head, epoch = await requirements.catalogue.sources.check_locator(
                ctx, src, locator, verify="verify_acl" in access.obligations
            )
            if epoch != stamp[0]:
                raise SnapshotConflict("Source policy changed.")
            heads.add(head)

    async def verify(unit: UnitOfWork) -> None:
        if not isinstance(unit, SecurityUnit):
            raise InvalidValue("The model reservation requires a governed writer.")
        if (await authority(unit, ctx)).stamp != stamp:
            raise PolicyDenied("The projection authority has changed.")
        data = await context_data(unit)
        invalid = await (await unit.security()).get(
            "context-invalidated", digest(asdict(reference))
        )
        if invalid is not None:
            raise MissingRecord("The package is invalidated.")
        await require_current(unit, package.task)
        if await data.erased(reference):
            raise MissingRecord("The package contains erased evidence.")
        current = await data.get(reference)
        if current.digest != package.digest:
            raise StorageIntegrity("Context changed before the model reservation.")
        for head in heads:
            if not await Sources.locator_current(unit, head):
                raise MissingRecord("A context source changed before the reservation.")
        await readable_segments(unit, ctx, current)

    async with requirements.writes.authorised(ctx, "context.read", reference, write=False) as (
        unit,
        _,
    ):
        await verify(unit)
    return PreparedContext(
        render_package(package), package.classification, FORMAT, verify, package.output_schema
    )


@dataclass(frozen=True)
class InputReproduction:
    state: Literal["available", "erased"]
    wire: bytes | None


async def reproduce(
    requirements: Requirements, ctx: RequestContext, task: Ref, ref: Ref
) -> InputReproduction:
    require_task(ctx, task)
    await requirements.policy.enforce(ctx, "context.read", task)
    async with requirements.writes.authorised(ctx, "context.read", ref, write=False) as (unit, _):
        record = await (await unit.repository(ModelInputRecord)).get(ref)
    from .citation_call import CITATION_FORMAT, render_question

    fmt = record.render_format
    citation = (
        fmt is not None
        and (fmt.name, fmt.version) == (CITATION_FORMAT.name, CITATION_FORMAT.version)
        and fmt.settings is not None
    )
    if record.context is None or (fmt != FORMAT and not citation) or record.input_parts is None:
        raise InvalidValue("The input has no supported context reproduction.")
    package_ref = record.context

    async def erased() -> bool:
        view = await ContextInspector(requirements).reopen(ctx, task, package_ref)
        if any(
            isinstance(item, ContextItemState) and item.state == "withheld" for item in view.items
        ):
            raise MissingRecord("Context unavailable.")
        return view.verification == "not verifiable: erased item"

    if await erased():
        return InputReproduction("erased", None)
    try:
        package = await replay(requirements, ctx, package_ref)
    except (StorageIntegrity, MissingRecord):
        if await erased():
            return InputReproduction("erased", None)
        raise
    if citation and fmt and fmt.settings:
        question = CitationQuestion.model_validate_json(canonical_json(fmt.settings.unpack()))
        async with ContextInspector(requirements).for_assessment(
            ctx, task, question.observation
        ) as (_, source):
            if source.package is None or source.view.reference != package_ref:
                raise MissingRecord("Verification input unavailable.")
            rendered = render_question(question, source.package, source.observation)
    else:
        rendered = render_package(package)
    wire = restore_wire(record.input_parts, rendered)
    if byte_address(wire) != record.input_digest:
        raise StorageIntegrity("Reproduced model input does not match the reserved digest.")
    return InputReproduction("available", wire)
