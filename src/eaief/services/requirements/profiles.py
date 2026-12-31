"""Versioned task-type profiles, candidate derivation and separate promotion."""

from dataclasses import asdict
from pathlib import Path
from typing import Literal

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    BudgetRefused,
    ConfigurationError,
    DeliveryFailed,
    EAIEFError,
    InvalidValue,
    OperationTimeout,
    PolicyDenied,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import ProposeRequirements, Requirement, RequirementProfile, TaskSpecification
from eaief.model.information import LifecycleStatus as Status
from eaief.model.output import InvalidModelOutput
from eaief.ports import SecurityUnit
from eaief.services.budget import CallBudget
from eaief.services.registry.catalog import record_validation, tenant_ref

from .intake import proposal_refusal, require_task, specification
from .proposals import ProfileDraft, ProposalModel
from .store import Writes, notice, reference
from .templates import ProfileTemplate

IN_FORCE = {Status.ACCEPTED, Status.ACTIVE}


async def select_profile(unit: SecurityUnit, task_type: str) -> RequirementProfile | None:
    repo = await unit.repository(RequirementProfile)
    current = []
    candidates = []
    for head in await repo.list():
        if head.task_type != task_type or head.lifecycle_status in {
            Status.SUPERSEDED,
            Status.REVOKED,
        }:
            continue
        if head.lifecycle_status in IN_FORCE:
            current.append(head)
            continue
        if head.lifecycle_status == Status.CANDIDATE:
            candidates.append(head)
        for row in reversed((await repo.history(head.id))[:-1]):
            if row.lifecycle_status in {Status.SUPERSEDED, Status.REVOKED}:
                break
            if row.lifecycle_status in IN_FORCE:
                current.append(row)
                break
    return max(current or candidates, key=lambda p: (p.created_at, p.revision, p.id), default=None)


def derivation_key(ctx: RequestContext, task: Ref, spec: TaskSpecification) -> str:
    return digest([ctx.principal, asdict(task), asdict(reference(spec))])


class Profiles:
    def __init__(self, writes: Writes, model: ProposalModel | None, derive_enabled: bool) -> None:
        self.writes = writes
        self.model = model
        self.derive_enabled = derive_enabled

    async def _store(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        profile: RequirementProfile,
        members: tuple[Requirement, ...],
    ) -> RequirementProfile:
        if profile.tenant != ctx.tenant or profile.created_by != ctx.principal:
            raise InvalidValue("Supply an author-bound profile in this tenant.")
        if len(set(profile.requirements)) != len(profile.requirements):
            raise InvalidValue("A profile cannot repeat a requirement.")
        if len(set(profile.knowledge)) != len(profile.knowledge):
            raise InvalidValue("A profile cannot repeat a knowledge selector.")
        repo = await unit.repository(RequirementProfile)
        if profile.revision > 1:
            history = await repo.history(profile.id)
            if not history or history[-1].task_type != profile.task_type:
                raise StorageConflict("A profile revision must retain its task type.")
        required = await unit.repository(Requirement)
        for r in members:
            if (
                r.tenant != ctx.tenant
                or r.created_by != ctx.principal
                or reference(r) not in profile.requirements
            ):
                raise InvalidValue("Supply the profile's exact local requirement revisions.")
            await required.append(r, r.revision - 1)
            await notice(
                unit,
                self.writes.policy,
                ctx,
                r,
                "requirement.changed",
                "Requirement revision stored.",
                (reference(profile),),
            )
        for ref in profile.requirements:
            await required.get(ref)
        await repo.append(profile, profile.revision - 1)
        await record_validation(
            unit,
            self.writes.policy,
            ctx,
            reference(profile),
            "Requirement profile " + profile.lifecycle_status.value + ".",
        )
        return profile

    async def install(
        self,
        ctx: RequestContext,
        profile: RequirementProfile,
        members: tuple[Requirement, ...] = (),
    ) -> RequirementProfile:
        key = digest(
            [profile.model_dump(mode="json"), [r.model_dump(mode="json") for r in members]]
        )
        return await self.writes.run(
            ctx,
            "admin.requirement.profile",
            tenant_ref(ctx.tenant),
            key,
            RequirementProfile,
            lambda unit: self._store(unit, ctx, profile, members),
        )

    async def install_configured(self, ctx: RequestContext, path: Path) -> RequirementProfile:
        """Install the explicitly configured revision with the administrator's authority."""
        template = ProfileTemplate.read(path)

        async def install(unit: SecurityUnit) -> RequirementProfile:
            profile, members = template.records(
                ctx.tenant, ctx.principal, self.writes.policy.clock.now().isoformat()
            )
            return await self._store(unit, ctx, profile, members)

        return await self.writes.run(
            ctx,
            "admin.requirement.profile",
            tenant_ref(ctx.tenant),
            digest(template.model_dump(mode="json")),
            RequirementProfile,
            install,
        )

    async def _candidate(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        task: Ref,
        members: tuple[Requirement, ...],
        expected: Ref | None = None,
    ) -> RequirementProfile:
        spec = await specification(unit, task)
        if expected and reference(spec) != expected:
            raise StorageConflict("The task specification changed during derivation.")
        existing = await select_profile(unit, spec.task_type)
        if existing is not None:
            return existing
        p = self.writes.policy
        profile = RequirementProfile(
            id=p.ids.new("prf"),
            revision=1,
            tenant=ctx.tenant,
            created_by=ctx.principal,
            created_at=p.clock.now(),
            task_type=spec.task_type,
            requirements=tuple(reference(r) for r in members),
            lifecycle_status=Status.CANDIDATE,
        )
        return await self._store(unit, ctx, profile, members)

    async def propose(
        self, ctx: RequestContext, command: ProposeRequirements
    ) -> RequirementProfile:
        require_task(ctx, command.task)
        if command.tenant != ctx.tenant or command.created_by != ctx.principal:
            raise InvalidValue("Supply a local, author-bound command.")
        return await self.writes.run(
            ctx,
            "requirement.propose",
            command.task,
            digest(command.model_dump(mode="json")),
            RequirementProfile,
            lambda unit: self._candidate(unit, ctx, command.task, command.requirements),
        )

    async def promote(self, ctx: RequestContext, candidate: Ref) -> RequirementProfile:
        async def apply(unit: SecurityUnit) -> RequirementProfile:
            repo = await unit.repository(RequirementProfile)
            p = await repo.get(candidate)
            if p.lifecycle_status != Status.CANDIDATE or (await repo.history(p.id))[-1] != p:
                raise StorageConflict("Only the current candidate revision can be promoted.")
            chosen = await select_profile(unit, p.task_type)
            if chosen is not None and chosen.lifecycle_status in IN_FORCE:
                raise StorageConflict("A profile is already in force for this task type.")
            promoted = RequirementProfile(
                id=p.id,
                tenant=p.tenant,
                revision=p.revision + 1,
                created_at=self.writes.policy.clock.now(),
                created_by=ctx.principal,
                task_type=p.task_type,
                requirements=p.requirements,
                lifecycle_status=Status.ACCEPTED,
                knowledge=p.knowledge,
            )
            return await self._store(unit, ctx, promoted, ())

        return await self.writes.run(
            ctx,
            "admin.requirement.promote",
            candidate,
            digest(asdict(candidate)),
            RequirementProfile,
            apply,
        )

    async def derive(
        self, ctx: RequestContext, task: Ref, budget: CallBudget | None = None
    ) -> RequirementProfile | None:
        require_task(ctx, task)
        action = "requirement.derive"
        async with self.writes.authorised(ctx, action, task, write=False) as (unit, _):
            spec = await specification(unit, task)
            key = derivation_key(ctx, task, spec)
            previous = await self.writes.previous(unit, ctx, action, key, RequirementProfile)
            if previous is not None:
                return previous
            current = await select_profile(unit, spec.task_type)
        if current is not None:
            return current
        if not self.derive_enabled:
            return None
        try:
            if self.model is None or budget is None:
                raise ConfigurationError("No budgeted proposal provider is available.")
            if budget.task != task:
                raise InvalidValue("The proposal budget must belong to this task.")
            proposal = await self.model.propose(
                self.writes.policy,
                ctx,
                budget,
                reference(spec),
                ProfileDraft,
            )
        except InvalidModelOutput:
            raise
        except (
            PolicyDenied,
            BudgetRefused,
            ConfigurationError,
            DeliveryFailed,
            OperationTimeout,
            OSError,
            TimeoutError,
        ) as exc:
            reason: Literal["derivation_denied", "derivation_unavailable"] = (
                "derivation_denied"
                if isinstance(exc, (PolicyDenied, BudgetRefused))
                else "derivation_unavailable"
            )
            await proposal_refusal(
                self.writes,
                ctx,
                task,
                action,
                key,
                exc.code if isinstance(exc, EAIEFError) else "provider-unavailable",
                reason,
            )
            return None
        p = self.writes.policy
        members = tuple(
            Requirement(
                id=p.ids.new("rqt"),
                tenant=ctx.tenant,
                revision=1,
                created_at=p.clock.now(),
                created_by=ctx.principal,
                description=r.description,
                priority=r.priority,
                selector=r.selector,
                predicate=r.predicate,
                evidence_rule=r.evidence_rule,
            )
            for r in proposal.requirements
        )
        return await self.writes.run(
            ctx,
            action,
            task,
            key,
            RequirementProfile,
            lambda unit: self._candidate(unit, ctx, task, members, reference(spec)),
        )
