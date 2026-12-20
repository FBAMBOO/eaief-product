"""Reconstruct the synthetic S4 installation in a new interpreter from immutable inputs."""

import json
from dataclasses import asdict, replace
from types import SimpleNamespace

from eaief import Engine
from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model import (
    ContextBudget,
    CreateTask,
    JsonObject,
    OriginalPrompt,
    RequestEnvelope,
    RunTask,
    StrategyVersion,
    TaskSpecification,
    TokenUsage,
)
from eaief.services.context import ContextDestination, ContextService
from eaief.services.requirements import Requirements
from eaief.services.task_actions import Proposal
from eaief.services.verification import (
    DeliveryGate,
    FormatVersion,
    InstalledVerifier,
    ProfilePolicy,
    Verification,
)
from tests.catalog.examples import Workshop
from tests.contract.test_model_observation_recovery import MODEL
from tests.simulators.actions.worker import fixture_document
from tests.workflow.dispatch import action_settings
from tests.workflow.embedded import runtime_for


async def installation(w, ctx, engine, scene, action):
    from tests.integration.test_workflow_processes import vars_from_context

    data = await fixture_document(w, action)
    (fmt,) = scene.verify.formats
    ((profile, kind),) = scene.verify.policies
    data.update(
        context=vars_from_context(ctx),
        reviewer=vars_from_context(engine.config.reviewer),
        manifest=asdict(engine.config.manifest),
        model=asdict(scene.adapter),
        resource=asdict(scene.ctx.destinations[scene.adapter].resource),
        finding=asdict(profile),
        kind=kind,
        fmt=asdict(fmt),
        planner=asdict(action.options.planner),
        profile=asdict(action.options.profile),
        proposal=action.proposal,
        specification=scene.s.model_dump_json(),
    )
    return data


def reopen(policy, service, data):
    """Use fresh services and handles. No live driver state crosses the pipe."""
    ctx = RequestContext(**data["context"])
    w = SimpleNamespace(
        ctx=ctx, service=policy, database=SimpleNamespace(store=policy.store, clock=policy.clock)
    )
    catalogue = Workshop(w)
    gates = Requirements(policy, catalogue.catalogue)
    model = Ref(**data["model"])
    planner = Ref(**data["planner"])

    async def count(caller, request):
        return TokenUsage(
            basis="estimated",
            count=len(request.messages[0].content.encode()),
            estimator="test byte counter",
        )

    destination = ContextDestination(
        Ref(**data["resource"]),
        MODEL,
        StrategyVersion(name="test byte counter", version="1"),
        count,
        ContextBudget(maximum=None),
    )
    context = ContextService(
        gates,
        {
            model: destination,
            planner: replace(destination, output_schema=JsonObject(Proposal.model_json_schema())),
        },
    )
    verifier = InstalledVerifier.load(
        StrategyVersion(name="structured-record", version="1"),
        frozenset({"record", "abstention"}),
        needs_format=True,
        timeout=2,
    )
    verify = Verification(context, (FormatVersion(**data["fmt"]),), (verifier,))
    verify.policies[Ref(**data["finding"]), data["kind"]] = ProfilePolicy(
        StrategyVersion(name="Test profile", version="1"), "routine"
    )
    scene = SimpleNamespace(
        w=w,
        catalogue=catalogue,
        ctx=context,
        gate=DeliveryGate(verify),
        adapter=model,
        s=TaskSpecification.model_validate_json(data["specification"]),
    )
    action = SimpleNamespace(
        options=action_settings(policy, ctx, data, lambda point: None), proposal=data["proposal"]
    )
    runtime = runtime_for(
        w,
        ctx,
        scene,
        action,
        Ref(**data["manifest"]),
        service,
        RequestContext(**data["reviewer"]),
        [],
        "action-unconditional",
    )
    return Engine(runtime), ctx, scene.s


async def drive(policy, service, data, point, stop):
    """One new process per stop, including a final process to drain the suffix."""
    engine, ctx, spec = reopen(policy, service, data)
    tasks = engine.tasks
    if "plan" in data:
        from tests.workflow.rounds import configure

        configure(engine, data, stop)
    if point in ("RUN-01", "RUN-02"):
        # The first two writes form a single transaction. Witness the first
        # pending mark before rollback and the second only after the commit.
        from eaief.adapters.storage.workflow import SQLWorkflowData

        write = SQLWorkflowData.checkpoint

        async def record(self, step):
            await write(self, step)
            print(json.dumps([step.stage, step.fence]), flush=True)
            if step.stage == "RUN-01":
                stop(step.stage, step.run)

        SQLWorkflowData.checkpoint = record
        binding = await tasks.intake.begin(
            ctx,
            CreateTask.model_validate_json(data["create"]),
            OriginalPrompt.model_validate_json(data["prompt"]),
            RequestEnvelope.model_validate_json(data["envelope"]),
            spec,
        )
        print(json.dumps(asdict(binding)), flush=True)
        stop("RUN-02", binding.run)
        raise AssertionError("No intake stop")
    if "binding" in data:
        from eaief.services.task_intake import Intake

        binding = Intake(
            **{k: Ref(**v) if isinstance(v, dict) else v for k, v in data["binding"].items()}
        )
        await tasks.intake.finish(ctx, binding, spec=spec)
    # Record invocations before entering the real stage, so an earlier
    # invocation cannot be masked by an idempotent result.
    original = tasks._drive
    calls = []

    async def witness(name, item):
        calls.append(name)
        print(json.dumps([name, item.lease.fence]), flush=True)
        return await original(name, item)

    def barrier(event, ref):
        if event == "committed":
            stop(calls[-1], ref)

    tasks._drive = witness
    local = tasks.workflow
    tasks.workflow = local.options.bind(local.access, local.stages, barrier=barrier)
    result = await tasks.run(ctx, RunTask.model_validate_json(data["command"]))
    await engine.close()
    print(result.status, flush=True)
