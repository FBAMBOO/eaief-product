"""Check captured credentials without reproducing a secret in an assertion diagnostic."""

from eaief.model import ModelInputRecord
from eaief.ports import transaction


async def assert_redacted(keys, world, ctx, observations, caplog, error=None):
    canary = keys.value.get_secret_value()
    surfaces = [caplog.text]
    seen = set()
    faults = [error] if error else []
    while faults:
        problem = faults.pop()
        if id(problem) in seen:
            continue
        seen.add(id(problem))
        surfaces.extend([str(problem), repr(problem), repr(problem.args)])
        if hasattr(problem, "problem_details"):
            surfaces.append(repr(problem.problem_details()))
        faults.extend(x for x in (problem.__cause__, problem.__context__) if x is not None)
    async with transaction(world.database.store, ctx, False) as unit:
        inputs = await unit.repository(ModelInputRecord)
        for row in observations:
            surfaces.extend(
                [row.model_dump_json(), (await inputs.get(row.input_record)).model_dump_json()]
            )
    for identifier in {row.egress_decision.id for row in observations}:
        decision, audit, _ = await world.evidence(identifier)
        surfaces.extend([decision.model_dump_json(), audit.model_dump_json()])
    if any(canary in surface for surface in surfaces):
        raise AssertionError("The credential appeared on a captured public or persistence surface.")
