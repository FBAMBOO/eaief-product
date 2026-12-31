"""Exercise the complete embedded analysis and check the delivered answer."""

import pytest

from tests.workflow.examples import rows, setup


def runtime_for(w, ctx, t, action, manifest, service, reviewer, sent, case, answer=None):
    """Bind the same script and pipeline in the driver and each replacement worker."""
    from eaief.kernel.config import Settings
    from eaief.ports import transaction
    from eaief.services.budget import BudgetedCalls, BudgetLedger
    from eaief.services.requirements import Enrichment, PlanTemplates, RoundBudget
    from eaief.services.retrieval import GovernedIndex
    from eaief.services.retrieval.plans import Retrieval
    from eaief.services.task_runtime import Runtime
    from eaief.services.workflow import WorkflowAccess
    from tests.acceptance.s1_verification_scenes import (
        render_package,
        scripted,
        wire,
    )
    from tests.acceptance.test_verification_delivery import part, raw
    from tests.integration.test_budget_ledger import (
        STAGE,
        observation,
        quantity,
    )
    from tests.workflow.examples import OPTIONS
    from tests.workflow.scenes import PREDICATE

    metrics = case.startswith("s2-")

    class Script:
        async def complete_context(self, caller, task, stage, adapter, package, **kwargs):
            async with transaction(w.database.store, caller, write=False) as unit:
                from eaief.ports.context_storage import context_data

                t.package = await (await context_data(unit)).get(package)
                # Independently recompute the pre-knowledge address for every S1/S2/S4 call.
                from eaief.kernel.canonical import digest

                original = t.package.model_dump(
                    mode="json",
                    exclude={
                        "id",
                        "revision",
                        "created_at",
                        "created_by",
                        "digest",
                        "content_digest",
                        "egress_decision",
                        "predecessor",
                    },
                )
                if t.ctx.knowledge is None:
                    assert all("knowledge" not in item for item in original["items"])
                assert digest(original) == t.package.content_digest
            if action and adapter == action.options.planner:
                text = action.proposal
            elif metrics:
                text = raw(part(t, value=t.facts, predicate=PREDICATE))
            elif answer:
                text = wire(t, answer)
            else:
                text = raw(
                    part(
                        t,
                        value="X"
                        if action or case in {"supported", "rebuild"}
                        else "Contradiction",
                    )
                )
            sent.append((render_package(t.package), text))
            model = scripted(t, sent[-1][0], t.package.output_schema, text)
            return await model.complete_context(caller, task, stage, adapter, package, **kwargs)

    ledger = BudgetLedger(w.service)
    retrieval = Retrieval(GovernedIndex(w.service), sources=t.catalogue.sources)
    loop = Enrichment(
        t.ctx.requirements,
        retrieval,
        ledger,
        PlanTemplates({}),
        RoundBudget(
            frozenset({"calls"}),
            lambda plans: (quantity(len(plans)),),
            lambda results, upper: observation(len(results)),
        ),
    )
    return Runtime(
        settings=Settings(control_mode=ctx.control_mode),
        location="workshop",
        adapter=t.adapter,
        manifest=manifest,
        access=WorkflowAccess(w.service, (service,)),
        options=OPTIONS,
        delivery=t.gate,
        calls=BudgetedCalls(ledger, {"completion": frozenset({"calls"})}),
        model=Script(),
        enrichment=loop,
        minimum=ctx.control_mode,
        label=STAGE,
        rounds=0 if case == "s2-missing" else 2,
        bounds=(quantity(1),),
        reviewer=reviewer,
        review_seconds=120,
        clarification_seconds=120,
        close_seconds=10,
        actions=action.options if action else None,
    )


async def embedded_analysis(
    world,
    case,
    tmp_path,
    *,
    exercise=None,
    interruption=None,
    retrieve=False,
    second=False,
    knowledge=(),
    hybrid=False,
    created=None,
    after=None,
):
    import json
    from dataclasses import replace

    from eaief import Engine
    from eaief.kernel.errors import ConfigurationError
    from eaief.kernel.refs import Ref
    from eaief.model import (
        AdapterManifest,
        CancelTask,
        CreateTask,
        ModelObservation,
        OriginalPrompt,
        RequestEnvelope,
        RunTask,
    )
    from eaief.ports import transaction
    from eaief.services.requirements.store import reference
    from tests.acceptance.s1_verification_scenes import (
        configure_format,
    )
    from tests.acceptance.test_s1_verification import SCRIPTS, check_041
    from tests.integration.test_budget_ledger import (
        definition,
        figures,
    )
    from tests.oracles.s1_verification import key
    from tests.policy.examples import permit
    from tests.requirements.examples import meta
    from tests.workflow.scenes import QUESTION, inspection_scene, metric_scene

    metrics = case.startswith("s2-")
    w = world
    service, reviewer = await setup(w)
    answer = next((a for a in SCRIPTS["answers"] if a["id"] == case), None)
    if metrics:
        t = await metric_scene(w, tmp_path, case)
        await w.install(
            permit("*"), destinations={t.ctx.destinations[t.adapter].resource.id: "restricted"}
        )
    else:
        t = await inspection_scene(
            w,
            tmp_path,
            SCRIPTS["scenes"][answer["scene"]] if answer else None,
            retrieve=retrieve,
            second=second,
            knowledge=knowledge,
        )
        if answer:
            await configure_format(t)
    ctx = w.request()
    if hybrid:
        from eaief.kernel.context import ControlMode

        ctx = replace(ctx, control_mode=ControlMode.HYBRID)
    sent = []
    action = None
    if case.startswith("action-"):
        from tests.workflow.actions import prepare

        action = await prepare(t, w, tmp_path, case)
        if case == "action-risk":
            from eaief.kernel.context import ControlMode

            ctx = replace(ctx, control_mode=ControlMode.HYBRID)

    manifest = AdapterManifest(
        **meta(w, "adp"),
        name="local",
        version="1",
        port="WorkflowEngine",
        capabilities=("checkpoints",),
        control_modes=(ctx.control_mode,),
        observable_fields=(),
        limitations=(),
    )
    async with transaction(w.database.store, ctx) as unit:
        await (await unit.repository(AdapterManifest)).append(manifest, 0)
    runtime = runtime_for(
        w,
        ctx,
        t,
        action,
        Ref("adapter", manifest.id, 1, ctx.tenant),
        service,
        reviewer,
        sent,
        case,
        answer,
    )
    ledger = runtime.calls.ledger
    for invalid in (replace(runtime, model=None), replace(runtime, location="")):
        with pytest.raises(ConfigurationError):
            Engine(invalid)
    engine = Engine(runtime)
    if case == "unassessed":
        from tests.requirements.examples import revise

        t.s = revise(t.s, task_type="Unregistered inspection")
    prompt = OriginalPrompt(
        **meta(w, "prm"),
        text=QUESTION
        if metrics
        else f"Which finding covers {t.s.subjects[0]} and {t.s.subjects[1]}?",
    )
    envelope = RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        control_mode=ctx.control_mode,
        trace_id=ctx.trace_id,
    )
    create = CreateTask(
        **meta(w, "cmd"),
        prompt=reference(prompt),
        request=reference(envelope),
        idempotency_key="inspection",
    )
    if interruption is not None:
        return await interruption(w, ctx, engine, t, action, create, prompt, envelope, sent)
    op = await engine.tasks.create(
        ctx,
        create,
        prompt,
        envelope,
        t.s,
    )
    t.task = op.task
    assert op.status == "running"
    if created is not None:
        await created(w, ctx, engine, op)
    with pytest.raises(ConfigurationError):
        engine.sync(engine.tasks.read, ctx, op.task)
    if case == "cancelled":
        from eaief.kernel.errors import MissingRecord

        operation = Ref("operation", op.id, op.revision, ctx.tenant)
        assert (await engine.tasks.read(ctx, op.task)).operation == op
        assert await engine.operations.read(ctx, operation) == op
        assert reviewer.tenant == ctx.tenant and reviewer.principal != ctx.principal
        for read, target in ((engine.tasks.read, op.task), (engine.operations.read, operation)):
            absent = replace(
                target, id=w.service.ids.new("tsk" if target.kind == "task" else "opr")
            )
            with pytest.raises(MissingRecord) as missing:
                await read(reviewer, absent)
            with pytest.raises(MissingRecord) as private:
                await read(reviewer, target)
            assert private.value.problem_details() == missing.value.problem_details()
        command = CancelTask(
            **meta(w, "cmd"), task=op.task, idempotency_key="withdraw", reason="Changed scope"
        )
        stopped = await engine.tasks.cancel(ctx, command)
        assert stopped.status == "cancelled" and not sent
        assert await engine.tasks.cancel(ctx, command) == stopped
        from tests.oracles.workflow_history import ANALYSIS, cancelled_history

        # 210.6.2 (L-3): the cancelled run's checkpoints, audits and every task edge.
        saved, task = await cancelled_history(w.database.store, ctx, op.run, ANALYSIS[:2])
        assert saved == stopped and task == (await engine.tasks.read(ctx, op.task)).task
        return
    budgets = [
        definition(w, op.task, level, 20 if action else 1) for level in ("task", "stage", "tenant")
    ]
    for budget in budgets:
        await ledger.configure(w.request(), budget)
    command = RunTask(**meta(w, "cmd"), task=op.task, idempotency_key="run")
    if exercise is not None:
        assert action is not None
        return await exercise(w, ctx, engine.tasks, op, command, action, sent)
    if case == "close":
        import anyio

        from eaief.kernel.errors import OperationTimeout, StorageConflict
        from eaief.ports.storage import require_lease

        entered = anyio.Event()
        leases = []

        async def pause(name, item):
            leases.append(item.lease)
            entered.set()
            await anyio.sleep_forever()

        async def worker():
            with pytest.raises(OperationTimeout):
                await engine.tasks.run(ctx, command)

        engine.tasks._drive = pause
        with anyio.fail_after(15):
            async with anyio.create_task_group() as group:
                group.start_soon(worker)
                await entered.wait()
                await engine.close()
        assert not engine.tasks._active and not sent
        with pytest.raises(ConfigurationError):
            await engine.tasks.run(ctx, command)
        async with transaction(w.database.store, ctx, False) as unit:
            with pytest.raises(StorageConflict):
                await require_lease(unit, leases[0])
        fresh = Engine(runtime)
        tick = await fresh.tasks.recover()
        assert tick.processed == (op.run,) and not tick.failed
        from tests.oracles.workflow_history import ANALYSIS, suspended_history

        # The recovered prefix is rebuilt from the store before anything else runs.
        recovered = await fresh.tasks.read(ctx, op.task)
        await suspended_history(w.database.store, ctx, recovered, ANALYSIS[:3], ())
        await fresh.close()
        return
    if case in {"rebuild", "still-invalid"}:
        from eaief.model import ContextBudget
        from eaief.model.context_address import context_ref

        project = t.ctx.projection
        projections = []

        async def invalidate_first(caller, request):
            built = await project(caller, request)
            package = built.result
            projections.append(context_ref(package))
            if len(projections) == 1:
                assert await t.ctx.invalidate(
                    w.request(), package.items[0].object_ref, "revoked"
                ) == (projections[0],)
                if case == "rebuild":
                    # A new destination ceiling changes the canonical input.
                    t.ctx.destinations[t.adapter] = replace(
                        t.ctx.destinations[t.adapter], budget=ContextBudget(maximum=64000)
                    )
            return built

        t.ctx.projection = invalidate_first
    if case == "supported":
        from pathlib import Path

        readme = Path(__file__).resolve().parents[2] / "README.md"
        section = readme.read_text(encoding="utf-8").split("## Run an embedded inspection", 1)[1]
        code = section.split("```python\n", 1)[1].split("```", 1)[0]
        example = {}
        exec(compile(code, "README.md", "exec"), example)

        async def prepare_run(task):
            assert task == op.task
            return command

        finished, state, sample = await example["inspect_record"](
            runtime, runtime.model, ctx, create, prompt, envelope, t.s, prepare_run
        )
        assert state == "completed" and sample.disposition == "released"
        assert sample.delivered_answer == sent[0][1]
    else:
        finished = await engine.tasks.run(ctx, command)
    if action:
        from tests.workflow.actions import check

        return await check(w, ctx, engine, op, action, case, sent)
    if case in ("unassessed", "s2-missing"):
        from eaief.model import SufficiencyReport

        report = (await rows(w, SufficiencyReport))[-1]
        view = await engine.tasks.read(ctx, op.task)
        assert view.task.state == "blocked" and view.task.outcome is None and not sent
        if case == "unassessed":
            assert report.decision == "not_evaluated"
            assert view.task.transition_reason == "unassessed"
            from tests.oracles.workflow_history import ANALYSIS, suspended_history

            await suspended_history(w.database.store, ctx, view, ANALYSIS[:7], ())
            return
        assert report.decision == "blocked"
        assert view.task.transition_reason is None
    if case == "still-invalid":
        assert len(projections) == 2 and projections[0] == projections[1]
        assert (await engine.tasks.read(ctx, op.task)).task.state == "blocked"
        assert not sent and not await rows(w, ModelObservation)
        from tests.oracles.workflow_history import ANALYSIS, suspended_history

        view = await engine.tasks.read(ctx, op.task)
        await suspended_history(w.database.store, ctx, view, ANALYSIS[:9], ())
        return
    if case == "rebuild":
        assert len(projections) == len(set(projections)) == 2
        assert context_ref(t.package) == projections[-1]
    if case == "s2-clarify":
        from eaief.model import ClarifyTask, ResumeTask, StageCheckpoint

        view = await engine.tasks.read(ctx, op.task)
        assert view.task.state == "waiting_human" and view.waiting and not sent, view
        revised = await engine.tasks.clarify(
            ctx,
            ClarifyTask(
                **meta(w, "cmd"),
                task=op.task,
                question=view.waiting.id,
                answer="Yes",
                idempotency_key="confirm",
            ),
        )
        engine = Engine(runtime)
        finished = await engine.tasks.resume(
            ctx,
            ResumeTask(
                **meta(w, "cmd"),
                task=op.task,
                reason="Confirmed",
                idempotency_key="continue",
            ),
        )
        assert (await engine.tasks.read(ctx, op.task)).task.specification == reference(revised)
        marks = await rows(w, StageCheckpoint)
        for stage in ("RUN-05", "RUN-08", "RUN-11"):
            assert sorted(m.iteration for m in marks if m.stage == stage) == [0, 1], stage
    if case == "s2-missing":
        view = await engine.tasks.read(ctx, op.task)
        assert view.task.state == "blocked" and view.gaps, (finished, view)
        assert view.task.delivery is None and not sent
        from eaief.model import ResumeTask

        reopen = ResumeTask(
            **meta(w, "cmd"),
            task=op.task,
            reason="Check for new findings",
            idempotency_key="refresh",
        )
        blocked = await engine.tasks.resume(ctx, reopen)
        refreshed = await engine.tasks.read(ctx, op.task)
        assert refreshed.task.state == "blocked" and refreshed.gaps and not sent
        assert refreshed.task.revision == view.task.revision + 2
        assert await engine.tasks.resume(ctx, reopen) == blocked
        from tests.oracles.workflow_history import ANALYSIS, suspended_history

        await suspended_history(
            w.database.store, ctx, refreshed, ANALYSIS[:7] + ANALYSIS[4:7], (), reopened=True
        )
        return
    assert finished.status == "completed", finished
    assert (
        await engine.operations.read(ctx, Ref("operation", op.id, op.revision, ctx.tenant))
        == finished
    )
    view = await engine.tasks.read(ctx, op.task)
    assert len(view.modes) == 1 and view.waiting is None
    if view.task.delivery is not None:
        from eaief.ports.knowledge_storage import LearningBatch, knowledge_data

        # 231.3: the terminal step scheduled learning for its delivery, once, and ran nothing.
        async with transaction(w.database.store, ctx, write=False) as unit:
            due = await (await knowledge_data(unit)).due(100)
        delivered_id = view.task.delivery.id
        assert [b for b in due if b.run == op.run.id] == [
            LearningBatch(op.run.id, delivered_id, delivered_id)
        ]
    if hybrid:
        assert view.task.effective_mode == ControlMode.HYBRID
    if (
        hybrid
        or case.startswith("041-")
        or case
        in {
            "supported",
            "unsupported",
            "rebuild",
            "s2-earlier",
            "s2-later",
            "s2-earlier-model",
            "s2-later-model",
            "s2-clarify",
        }
    ):
        from tests.oracles.workflow_history import ANALYSIS, completed_history

        route = ANALYSIS[:8] + ANALYSIS[4:] if case == "s2-clarify" else ANALYSIS
        saved, task, modes, _ = await completed_history(w.database.store, ctx, op.run, route)
        assert (saved, task, modes) == (finished, view.task, view.modes)
    assert await engine.tasks.run(ctx, command) == finished and len(sent) == 1
    assert all(subject in sent[0][0] for subject in t.s.subjects)
    (seen,) = await rows(w, ModelObservation)
    assert seen.output == sent[0][1]
    delivered = await engine.tasks.delivered(ctx, op.task)
    if answer:
        from eaief.model import Claim, ClaimAssessment
        from eaief.ports.delivery_storage import delivery_data
        from tests.oracles.s1_trace import trace_delivery

        ref = view.task.delivery
        async with transaction(w.database.store, ctx, write=False) as unit:
            data = await delivery_data(unit)
            row = await data.get(ref)
            present, _ = await trace_delivery(unit, ref)
            assert present == sum(slot.present for slot in await data.claims(ref))
            measured = [
                (
                    await (await unit.repository(Claim)).get(item.claim),
                    await (await unit.repository(ClaimAssessment)).get(item.assessment),
                )
                for item in await data.claims(ref)
            ]
        assert row.raw_answer == seen.output
        assert row.disposition == delivered.disposition == key()[case]["disposition"]
        assert delivered.delivered_answer == (
            seen.output if row.disposition == "released" else None
        )
        await check_041(t, answer, ref, row, measured)
    elif metrics:
        assert delivered.disposition == "released" and delivered.delivered_answer == seen.output
        assert json.loads(delivered.delivered_answer)["parts"][0]["claim"]["value"] == t.expected
        if "earlier" in case:
            assert all(
                key not in sent[0][0]
                for key in (
                    "as_known_at_period_3",
                    "late_correction",
                    "components",
                    "change_at_period_3",
                )
            )
    elif case in {"supported", "rebuild"}:
        assert (view.task.state, view.task.outcome) == ("completed", "released")
        assert delivered.delivered_answer == seen.output
        from eaief.ports.delivery_storage import delivery_data
        from tests.oracles.s1_trace import trace_delivery

        async with transaction(w.database.store, ctx, write=False) as unit:
            present, chains = await trace_delivery(unit, view.task.delivery)
            slots = await (await delivery_data(unit)).claims(view.task.delivery)
        assert present == sum(slot.present for slot in slots) > 0 and chains
    else:
        assert (view.task.state, view.task.outcome) == ("partial", "withheld")
        assert delivered.delivered_answer is None
    for budget in budgets:
        assert await figures(ledger, w, budget) == (0, 1, False)
    if after is not None:
        await after(w, ctx, engine, op, t)
    await w.chain()
