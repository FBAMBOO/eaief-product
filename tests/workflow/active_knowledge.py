"""One active knowledge item for a scene whose subject is what follows its use or its stop.

Promotion through three votes is proven by test_knowledge_ordering. Here the proposal and the use
are the product's own; only the reviewed promotion between them is written directly.
"""

from types import SimpleNamespace

from sqlalchemy import select

from eaief import model as m
from eaief.adapters.storage.schema import knowledge_indexes
from eaief.kernel.errors import MissingRecord
from eaief.kernel.refs import Ref
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import Knowledge, KnowledgeUse
from eaief.services.knowledge.records import ref
from tests.integration.test_knowledge_ordering import RULES, command
from tests.requirements.examples import meta, revise


async def parents(w, item, unit=None):
    """Everything the item's revision is recorded as resting on."""
    if unit is None:
        async with transaction(w.database.store, w.ctx, write=False) as unit:
            return await parents(w, item, unit)
    rows = await unit.scope.db.execute(
        select(knowledge_indexes["knowledge_dependencies"]).filter_by(
            tenant=w.ctx.tenant,
            child_kind="knowledge",
            child_id=item.id,
            child_revision=item.revision,
        )
    )
    return {Ref(r.parent_kind, r.parent_id, r.parent_revision, r.tenant) for r in rows}


async def activate(w, candidate):
    """Write the state a completed promotion leaves: the revision, its lineage and its slot."""
    active = revise(candidate, revision=candidate.revision + 1, state=m.KnowledgeState.ACTIVE)
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.repository(m.KnowledgeItem)).append(active, candidate.revision)
        data = await knowledge_data(unit)
        await data.link(await parents(w, candidate, unit), ref(active))
        await data.swap(active.scope, active.series, None, ref(active))
    return active


async def in_use(w, consumer, series="inspection"):
    """Record the consumer's use of an active item on a usable final witness of the scene."""
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        found = [e for e in await (await unit.repository(m.Evidence)).list() if e.is_final]
    service = Knowledge(w.service, RULES)
    for evidence in found:
        key = Ref("evidence", evidence.id, evidence.revision, evidence.tenant)
        claim = m.Claim(
            **meta(w, "clm"),
            subjects=evidence.subjects,
            predicate=evidence.predicate,
            conclusion=evidence.conclusion,
            citations=(key,),
            material=True,
            epistemic_status=EpistemicStatus.OBSERVED,
            lifecycle_status=LifecycleStatus.RAW,
        )
        async with transaction(w.database.store, w.ctx) as unit:
            await (await unit.repository(m.Claim)).append(claim, 0)
        proposal = command(
            w,
            w.ctx,
            m.ProposeKnowledge,
            claim=ref(claim),
            evidence=(key,),
            series=series,
            knowledge_class="high_risk",
        )
        try:
            result = await service.execute(w.request(), proposal)
        except MissingRecord:
            continue
        break
    else:
        raise AssertionError("No usable witness in this scene.")
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        candidate = await (await unit.repository(m.KnowledgeItem)).get(result)
    active = await activate(w, candidate)
    admitted = await KnowledgeUse(w.service, RULES).use(w.request(), consumer, active.scope, series)
    assert admitted is not None and admitted.item == active
    return SimpleNamespace(service=service), active
