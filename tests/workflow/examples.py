"""A requester, a separate coordinator and short, store-only stage functions."""

from dataclasses import replace

from eaief.kernel.context import ControlMode
from eaief.kernel.errors import EAIEFError
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import OriginalPrompt, RequestEnvelope, Task, TaskSpecification, TaskState
from eaief.ports import transaction
from eaief.ports.workflow import Advance, Stage
from eaief.services.workflow import WorkflowAccess
from tests.policy.examples import permit

OPTIONS = dict(
    lease_seconds=60,
    renew_seconds=15,
    stage_seconds=30,
    task_seconds=3600,
    retry_seconds=5,
    retries=1,
    tick_seconds=10,
    tenant_limit=10,
    tick_limit=100,
)


async def setup(w):
    service = w.target(prefix="pri")
    user = w.target(prefix="pri")
    for target, name in ((service, "Run coordinator"), (user, "Report requester")):
        await w.identity.create_principal(w.request(), target, name)
    await w.install(permit("workflow.*"))
    return replace(w.request(), principal=service.id), replace(w.request(), principal=user.id)


async def stranger(w, ctx):
    """Another requester of the same tenant, under the same installed policy."""
    other = w.target(prefix="pri")
    await w.identity.create_principal(w.request(), other, "Second requester")
    return replace(ctx, principal=other.id, request_id=w.service.ids.new("req"))


async def intake(w, ctx):
    def values(cls):
        return dict(
            id=w.service.ids.new(cls.prefix),
            tenant=ctx.tenant,
            revision=1,
            created_at=w.database.clock.now(),
            created_by=ctx.principal,
        )

    prompt = OriginalPrompt(**values(OriginalPrompt), text="Count the inspected components.")
    envelope = RequestEnvelope(
        **values(RequestEnvelope),
        prompt=Ref("other_registered", prompt.id, 1, ctx.tenant),
        principal=ctx.principal,
        purpose=ctx.purpose,
        control_mode=ControlMode.AGENT_AUTONOMOUS,
        trace_id=ctx.trace_id,
    )
    spec = TaskSpecification(
        **values(TaskSpecification),
        task_type="count",
        objective="Count",
        subjects=("components",),
        constraints=(),
        criteria=("Provide a count.",),
    )
    task = Task(
        **values(Task),
        request=Ref("other_registered", envelope.id, 1, ctx.tenant),
        specification=Ref("specification", spec.id, 1, ctx.tenant),
        state=TaskState.RECEIVED,
    )
    async with transaction(w.database.store, ctx) as unit:
        for row in (prompt, envelope, spec, task):
            await (await unit.repository(type(row))).append(row, 0)
    return task


def temporary_failure(monkeypatch, message):
    # Keep the synthetic retry signal local to this exception. A subclass would
    # enter the public error inventory as soon as pytest imports the module.
    error = EAIEFError(message)
    monkeypatch.setattr(error, "code", "temporary-workshop-problem")
    render = error.problem_details

    def details(*, instance=None):
        return render(instance=instance) | {"retryable": True}

    monkeypatch.setattr(error, "problem_details", details)
    return error


def pipeline(calls, *, wait=10, work=None):
    async def first(step):
        calls.append(("scope", step.context))
        return Advance(TaskState.SCOPED, wait_seconds=wait)

    async def second(step):
        calls.append(("assess", step.context))
        return Advance(TaskState.ENRICHING)

    async def finish(step):
        calls.append(("finish", step.context))
        if work:
            await work(step)
        return Advance(TaskState.PARTIAL, outcome="ungated")

    return (
        Stage("scope", "1", first, "continue"),
        Stage("assess", "1", second),
        Stage("finish", "1", finish),
    )


def engine(w, service, stages, *, name="local", barrier=None, **options):
    manifest = discover_plugins("eaief.workflow")[name]
    return manifest.factory(OPTIONS | options).bind(
        WorkflowAccess(w.service, (service,)), stages, **({"barrier": barrier} if barrier else {})
    )


async def rows(w, cls):
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        return await (await unit.repository(cls)).list()


async def drive(local, ctx, run, holder="first"):
    return await local.resume(ctx, run, await local.acquire(run, holder))
