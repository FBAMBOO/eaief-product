"""Bind a search to the exact WP-07 input and the generations visible to its caller."""

from dataclasses import asdict

from pydantic import JsonValue

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.model import RetrievalPlan
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import catalogue_data
from eaief.ports.index_storage import index_data
from eaief.ports.source_storage import source_data
from eaief.services.policy.enforcement import authority


async def retrieval_key(unit: SecurityUnit, ctx: RequestContext, plan: RetrievalPlan) -> str:
    """Source and method order affect per-plan caps; arbitrary live query text is significant."""
    data = await source_data(unit)
    sources: list[JsonValue] = []
    for ref in plan.sources:
        setting = await data.get("source_settings", ref.id, "current")
        snap = await data.get("source_views", ref.id, "latest")
        sources.append(
            [asdict(ref), setting.unpack() if setting else None, snap.unpack() if snap else None]
        )
    methods = set(plan.methods)
    index = (
        asdict(await (await index_data(unit)).state()) if methods & {"lexical", "vector"} else None
    )
    catalogue = (
        await (await catalogue_data(unit)).generation()
        if methods & {"catalogue", "relation"}
        else None
    )
    inputs = plan.model_dump(
        mode="json",
        exclude={"id", "revision", "created_at", "created_by", "digest", "task", "budget"},
    )
    return digest(
        [
            inputs,
            sources,
            index,
            catalogue,
            ctx.principal,
            ctx.purpose,
            ctx.control_mode.value,
            list((await authority(unit, ctx)).stamp),
        ]
    )
