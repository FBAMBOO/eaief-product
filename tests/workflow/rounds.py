from datetime import timedelta
from pathlib import Path


def configure(engine, data, stop):
    """Put observation points only at service returns and between existing calls."""
    from eaief.model import RetrievalPlan
    from eaief.services.requirements import enrichment

    loop = engine.config.enrichment
    plan = RetrievalPlan.model_validate_json(data["plan"])
    calls = Path(data["calls"])

    async def planner(ctx, spec, member, gap, round_number):
        assert round_number == 0
        return (plan,)

    execute = loop.retrieval.execute

    async def record(ctx, current):
        with calls.open("a", encoding="ascii") as stream:
            print(current.id, file=stream, flush=True)
        return await execute(ctx, current)

    loop.planner = planner
    loop.retrieval.execute = record
    if stop is None:
        return
    gaps = enrichment.open_gaps
    keys = loop._keys
    evaluate = loop.gate.evaluate

    async def discovered(*args):
        result = await gaps(*args)
        if result:
            stop("RUN-06", None)
        return result

    async def planned(*args):
        result = await keys(*args)
        if result:
            stop("RUN-07", None)
        return result

    async def resolved(*args, **kwargs):
        if kwargs.get("retrieved"):
            # The result references have been read from either the just-settled
            # round or its journal. Evaluation resolves them against the evidence.
            stop("RUN-09", None)
        result = await evaluate(*args, **kwargs)
        if kwargs.get("retrieved") and result.evidence:
            stop("RUN-10", None)
        return result

    enrichment.open_gaps = discovered
    loop._keys = planned
    loop.gate.evaluate = resolved


async def interrupt_round(w, service, data, stages):
    import json
    import signal

    from tests.integration.test_workflow_processes import workers
    from tests.workflow.examples import OPTIONS
    from tests.workflow.interruptions import marks

    before = await marks(w)
    assert before[-1].stage == "RUN-05" and before[-1].next_stage == "RUN-08"
    prior = before[-1].fence
    for point in stages:
        ((code, trace),) = await workers(w, service, None, point, script=data)
        assert code == -signal.SIGKILL, trace
        entry, name = trace.splitlines()
        assert name == point
        stage, fence = json.loads(entry)
        assert stage == "RUN-08" and fence > prior
        prior = fence
        # RUN-06/07/09/10 have no standalone workflow checkpoint. The
        # completed round has its own atomic journal and debit.
        assert await marks(w) == before
        calls = Path(data["calls"])
        if point in {"RUN-06", "RUN-07"}:
            assert not calls.exists()
        else:
            assert len(calls.read_text(encoding="ascii").splitlines()) == 1
        w.database.clock.advance(timedelta(seconds=OPTIONS["lease_seconds"] + 1))


async def account(w, data):
    from eaief.model import EnrichmentRun
    from tests.workflow.examples import rows

    (run,) = await rows(w, EnrichmentRun)
    assert run.stop_reason == "sufficient"
    (round_,) = run.rounds
    (plan,) = round_.plans
    assert Path(data["calls"]).read_text(encoding="ascii").splitlines() == [plan.id]
    (cost,) = run.spend
    assert cost.booked.value == 1
