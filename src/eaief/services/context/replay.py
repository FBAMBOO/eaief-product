"""Recheck a stored request's source bytes and current access before returning it."""

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, SnapshotConflict
from eaief.kernel.refs import Ref
from eaief.model import ContextPackage, EmbeddingSegment, InformationObject
from eaief.ports import SecurityUnit
from eaief.ports.context_storage import context_data
from eaief.services.policy.enforcement import authority
from eaief.services.requirements import Requirements
from eaief.services.retrieval.embedding import read_embedding_segments
from eaief.services.sources.registry import Sources


async def readable_segments(
    unit: SecurityUnit, ctx: RequestContext, package: ContextPackage
) -> set[tuple[Ref, str]]:
    locators = set()
    for item in package.items:
        part = EmbeddingSegment.model_validate_json(item.citation)
        (content,) = await read_embedding_segments(unit, ctx, (part,))
        if (
            content is None
            or content.text != item.text
            or content.classification != item.classification
        ):
            raise MissingRecord("Context unavailable.")
        obj = await (await unit.repository(InformationObject)).get(part.object_ref)
        locators.add((obj.provenance.source, obj.provenance.locator))
    return locators


async def replay(requirements: Requirements, ctx: RequestContext, ref: Ref) -> ContextPackage:
    """Redeem a previous projection under today's permissions without evaluating the gate."""
    async with requirements.writes.authorised(ctx, "context.read", ref, write=False) as (unit, _):
        stamp = (await authority(unit, ctx)).stamp
        package = await (await context_data(unit)).get(ref)
        locators = await readable_segments(unit, ctx, package)
    heads = set()
    if locators:
        decision = await requirements.policy.enforce(
            ctx, "retrieval.query", ref, supported=frozenset({"verify_acl"})
        )
        for source, locator in locators:
            head, epoch = await requirements.catalogue.sources.check_locator(
                ctx, source, locator, verify="verify_acl" in decision.obligations
            )
            if epoch != stamp[0]:
                raise SnapshotConflict("Authority changed before replay.")
            heads.add(head)
    async with requirements.writes.authorised(ctx, "context.read", ref, write=False) as (unit, _):
        if (await authority(unit, ctx)).stamp != stamp:
            raise SnapshotConflict("Authority changed before replay.")
        for head in heads:
            if not await Sources.locator_current(unit, head):
                raise MissingRecord("Context unavailable.")
        result = await (await context_data(unit)).get(ref)
        await readable_segments(unit, ctx, result)
        return result
