"""Construct fixed English tasks, exact catalogue witnesses and explicit profile revisions."""

from eaief.kernel.canonical import canonical_json
from eaief.model import (
    AuthorityScope,
    EvaluateGate,
    EvidenceRule,
    JsonObject,
    Requirement,
    RequirementProfile,
    TaskSpecification,
)
from eaief.model.information import LifecycleStatus as Status
from eaief.model.tasks import EvidenceSelector, KnowledgeSelector
from eaief.ports import transaction
from eaief.services.requirements import Requirements
from eaief.services.requirements.store import reference
from tests.catalog.examples import Workshop


def meta(w, prefix):
    return dict(
        id=w.service.ids.new(prefix),
        tenant=w.ctx.tenant,
        revision=1,
        created_at=w.database.clock.now(),
        created_by=w.ctx.principal,
    )


def revise(row, **fields):
    return type(row).model_validate_json(
        canonical_json(row.model_dump(mode="json", exclude={"digest"}) | fields)
    )


def spec(w, kind="inspection", left="North", right="South", **kw):
    data = dict(
        task_type=kind,
        objective="Determine whether the inspection found a breach.",
        subjects=(left, right),
        constraints=(),
        criteria=("Identify the applicable final finding.",),
        fields=JsonObject({"left": left, "right": right}),
    )
    return TaskSpecification(**meta(w, "spc"), **(data | kw))


def requirement(
    w,
    *,
    left="North",
    right="South",
    predicate="inspection",
    kind="workshop.finding",
    priority="required",
    rule=None,
    selector=None,
    condition=None,
    **changes,
):
    authority = AuthorityScope(domain="Workshop", subjects=(left, right), predicates=(predicate,))
    rule = rule or EvidenceRule(
        authority=authority, max_age_seconds=None, minimum_status=Status.RAW, independent_sources=1
    )
    selector = selector or EvidenceSelector(
        channel="catalogue",
        type_id=kind,
        type_revision=1,
        subject_fields=("left", "right"),
        predicate=predicate,
        record_status="final",
    )
    fields = (
        dict(
            description="An applicable inspection finding",
            priority=priority,
            predicate=condition,
            evidence_rule=rule,
            selector=selector,
        )
        | changes
    )
    return Requirement(**meta(w, "rqt"), **fields)


def profile(w, spec, members, status=Status.ACTIVE, knowledge=()):
    return RequirementProfile(
        **meta(w, "prf"),
        task_type=spec.task_type,
        requirements=tuple(reference(r) for r in members),
        lifecycle_status=status,
        knowledge=knowledge,
    )


def gate(w, task, stage="Assess inspection"):
    return EvaluateGate(
        **meta(w, "cmd"), idempotency_key=w.service.ids.new("req"), task=task, stage=stage
    )


def slots(*series, scope="workshop"):
    return tuple(KnowledgeSelector(scope=scope, series=name) for name in series)


async def register(w, service, task, s, members, status=Status.ACTIVE, knowledge=()):
    await service.specifications.submit(w.request(), task, s)
    p = profile(w, s, members, status, knowledge)
    await service.profiles.install(w.request(), p, members)
    return p


async def reasons(w, report):
    from eaief.model import Gap

    async with transaction(w.database.store, w.ctx, write=False) as u:
        return tuple([(await (await u.repository(Gap)).get(ref)).reason for ref in report.gaps])


async def workshop(w):
    workshop = await Workshop(w).install()
    return workshop, Requirements(w.service, workshop.catalogue)


async def source(workshop, records, subjects, predicate="inspection"):
    target = await workshop.source(records, subjects, predicate)
    await workshop.ingest(target)
    await workshop.derive(target)
    return target
