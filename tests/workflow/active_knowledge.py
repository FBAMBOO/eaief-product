"""One active knowledge item for a scene whose subject is what follows its use or its stop.

Promotion through three votes is proven by test_knowledge_ordering. Here the proposal and the use
are the product's own; the promotion between them is written directly (`activate`), and only as far
as a stop or a use reads it: the active revision, its lineage and its slot.

Not written, so no test may read them from an item made here: the review case (reviewers, their
roles and keys, the claim assessment and the verification procedure), the votes, the verified and
accepted revisions between the candidate and the active one, the transition record of each step,
and the audit entries and events of the promotion. test_knowledge_tasks compares such an item with
a promoted one in every record a use, a stop and a notice read.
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
from eaief.services.knowledge.footing import lose
from eaief.services.knowledge.records import Writer, ref
from eaief.services.requirements.store import Writes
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


async def in_use(
    w,
    consumer,
    series="inspection",
    *,
    subjects=None,
    dependencies=(),
    knowledge_class="high_risk",
):
    """Record the consumer's use of an active item on a usable final witness of the scene.

    `subjects` chooses the witness; `dependencies` are the items the new one rests on.
    """
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        found = [
            e
            for e in await (await unit.repository(m.Evidence)).list()
            if e.is_final and (subjects is None or set(e.subjects) == set(subjects))
        ]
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
            knowledge_class=knowledge_class,
            dependencies=tuple(dependencies),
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
    return SimpleNamespace(service=service, evidence=key, obj=evidence.object_ref), active


async def unreadable(w, cause):
    """The service operation's own body (context/service.py), for scenes without that service."""
    writes = Writes(w.service).authorised(
        w.request(), "admin.context.invalidate", cause, write=True
    )
    async with writes as (unit, decision):
        now = w.database.clock.now()
        await lose(Writer(w.service, w.ctx, unit, decision, now), cause, "unreadable")
