"""Specification intake and the durable causes of unsuccessful proposal attempts."""

from collections.abc import Awaitable, Callable
from dataclasses import asdict, replace

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    EAIEFError,
    InvalidValue,
)
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, OriginalPrompt, Task, TaskSpecification, Validation
from eaief.model.tasks import UnevaluatedReason
from eaief.ports import SecurityUnit
from eaief.services.budget import CallBudget
from eaief.services.registry.catalog import record_validation

from .proposals import ProposalModel, SpecificationDraft
from .store import Writes, notice, reference
from .task_inputs import bind_prompt


async def specification(unit: SecurityUnit, task: Ref) -> TaskSpecification:
    record = await (await unit.security()).get("task-specification", task.id)
    if record is None:
        target = (await (await unit.repository(Task)).get(task)).specification
    else:
        item = record.unpack()
        target = Ref("specification", str(item["id"]), int(str(item["revision"])), task.tenant)
    return await (await unit.repository(TaskSpecification)).get(target)


def require_task(ctx: RequestContext, task: Ref) -> None:
    if task.kind != "task" or task.tenant != ctx.tenant:
        raise InvalidValue("Supply a task in the caller's tenant.")


async def proposal_refusal(
    writes: Writes,
    ctx: RequestContext,
    task: Ref,
    operation: str,
    key: str,
    cause: str,
    reason: UnevaluatedReason | None = None,
) -> None:
    """Bind a sanitized refusal and its validation event outside the failed provider call."""
    policy = writes.policy
    ctx = replace(ctx, request_id=digest([ctx.request_id, operation, "refusal"]))

    async def save(unit: SecurityUnit) -> Validation:
        result = Validation(
            id=policy.ids.new("val"),
            revision=1,
            tenant=ctx.tenant,
            created_by=ctx.principal,
            created_at=policy.clock.now(),
            target=task,
            outcome="failed",
            evidence=(),
            detail=cause,
        )
        await (await unit.repository(Validation)).append(result, 0)
        if reason is not None:
            await (await unit.security()).put(
                "profile-derivation", key, JsonObject({"reason": reason})
            )
        await notice(unit, policy, ctx, result, "validation.completed", cause)
        return result

    await writes.run(ctx, operation, task, digest([key, cause]), Validation, save)


class Specifications:
    def __init__(self, writes: Writes, model: ProposalModel | None) -> None:
        self.writes = writes
        self.model = model

    async def _save(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        task: Ref,
        spec: TaskSpecification,
        *,
        model_derived: bool = False,
    ) -> TaskSpecification:
        if spec.tenant != ctx.tenant or spec.created_by != ctx.principal:
            raise InvalidValue("The specification must belong to its tenant and submitting author.")
        if spec.fields is not None and any(
            a.field in spec.fields.unpack() for a in spec.ambiguities
        ):
            raise InvalidValue("An ambiguous field cannot also contain an asserted value.")
        await (await unit.repository(TaskSpecification)).append(spec, spec.revision - 1)
        await (await unit.security()).put(
            "task-specification", task.id, JsonObject(asdict(reference(spec)))
        )
        await (await unit.security()).put(
            "specification-origin",
            digest(asdict(reference(spec))),
            JsonObject({"origin": "model" if model_derived else "caller"}),
        )
        await record_validation(
            unit, self.writes.policy, ctx, reference(spec), "Task specification accepted."
        )
        return spec

    async def submit_bound(
        self,
        ctx: RequestContext,
        task: Ref,
        fingerprint: str,
        prepare: Callable[[SecurityUnit], Awaitable[TaskSpecification]],
        *,
        initial: bool = False,
    ) -> TaskSpecification:
        """Run a binding check and publish its specification in one authorized write."""
        require_task(ctx, task)

        async def save(unit: SecurityUnit) -> TaskSpecification:
            spec = await prepare(unit)
            if initial:
                state = await unit.security()
                if spec.revision != 1 or await state.get("task-specification", task.id) is not None:
                    raise InvalidValue("Intake must supply the first specification.")
            else:
                current = await specification(unit, task)
                if spec.id != current.id or spec.revision != current.revision + 1:
                    raise InvalidValue("Clarification must revise the current specification.")
            return await self._save(unit, ctx, task, spec)

        return await self.writes.run(
            ctx,
            "requirement.specify",
            task,
            digest(["initial" if initial else "clarify", asdict(task), fingerprint]),
            TaskSpecification,
            save,
        )

    async def submit(
        self, ctx: RequestContext, task: Ref, spec: TaskSpecification
    ) -> TaskSpecification:
        require_task(ctx, task)
        return await self.writes.run(
            ctx,
            "requirement.specify",
            task,
            digest([asdict(task), spec.model_dump(mode="json")]),
            TaskSpecification,
            lambda unit: self._save(unit, ctx, task, spec),
        )

    async def from_prompt(
        self, ctx: RequestContext, task: Ref, prompt: OriginalPrompt, budget: CallBudget
    ) -> TaskSpecification:
        require_task(ctx, task)
        if prompt.tenant != ctx.tenant or budget.task != task:
            raise InvalidValue("The prompt and budget must belong to the task.")
        action = "requirement.specify"
        key = digest(
            [
                asdict(task),
                prompt.model_dump(mode="json"),
                budget.stage,
                [v.model_dump(mode="json") for v in budget.bounds],
                budget.expires_at.isoformat(),
            ]
        )
        async with self.writes.authorised(ctx, action, task, write=False) as (unit, _):
            prior = await self.writes.previous(unit, ctx, action, key, TaskSpecification)
            if prior is not None:
                return prior
        try:
            if self.model is None:
                raise ConfigurationError("No proposal provider is configured.")
            async with self.writes.authorised(ctx, action, task, write=True) as (unit, permit):
                source = await bind_prompt(unit, ctx, task, prompt)
                await self.writes.policy.change_record(
                    unit, ctx, permit, JsonObject({"prompt": asdict(source)})
                )
            proposal = await self.model.propose(
                self.writes.policy, ctx, budget, source, SpecificationDraft
            )
        except (EAIEFError, OSError, TimeoutError) as error:
            await proposal_refusal(
                self.writes,
                ctx,
                task,
                action,
                key,
                error.code if isinstance(error, EAIEFError) else "provider-unavailable",
            )
            if isinstance(error, EAIEFError):
                raise
            raise ConfigurationError("The proposal provider is unavailable.") from error
        spec = TaskSpecification(
            id=self.writes.policy.ids.new("spc"),
            revision=1,
            tenant=ctx.tenant,
            created_at=self.writes.policy.clock.now(),
            created_by=ctx.principal,
            task_type=proposal.task_type,
            objective=proposal.objective,
            subjects=proposal.subjects,
            constraints=proposal.constraints,
            criteria=proposal.criteria,
            fields=proposal.fields,
            ambiguities=proposal.ambiguities,
        )
        return await self.writes.run(
            ctx,
            action,
            task,
            key,
            TaskSpecification,
            lambda unit: self._save(unit, ctx, task, spec, model_derived=True),
        )
