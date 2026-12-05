"""Check captured credentials without reproducing a secret in an assertion diagnostic."""

from eaief.model import ModelInputRecord, PolicyAuditRecord, PolicyDecision
from eaief.ports import transaction


async def assert_redacted(keys, world, ctx, observations, caplog, error=None, *, spellings=()):
    canary = keys.value.get_secret_value()
    surfaces = [caplog.text]
    seen = set()
    faults = [error] if error else []
    while faults:
        problem = faults.pop()
        if id(problem) in seen:
            continue
        seen.add(id(problem))
        surfaces.extend([str(problem), repr(problem), repr(problem.args), repr(vars(problem))])
        if hasattr(problem, "problem_details"):
            surfaces.append(repr(problem.problem_details()))
        faults.extend(x for x in (problem.__cause__, problem.__context__) if x is not None)
    surfaces.extend(row.model_dump_json() for row in observations)
    async with transaction(world.database.store, ctx, False) as unit:
        inputs = await unit.repository(ModelInputRecord)
        for ref in {row.input_record for row in observations}:
            surfaces.append((await inputs.get(ref)).model_dump_json())
        audit_rows = await (await unit.repository(PolicyAuditRecord)).list()
        decisions = await unit.repository(PolicyDecision)
        epochs = set()
        for ref in {row.egress_decision for row in observations}:
            decision = await decisions.get(ref)
            (audit,) = [row for row in audit_rows if row.decision == ref]
            surfaces.extend([decision.model_dump_json(), audit.model_dump_json()])
            epochs.add(decision.policy_epoch)
        security = await unit.security()
        for epoch in epochs:
            surfaces.append(repr((await security.bundle(epoch)).unpack()))
    if any(value in surface for value in {canary, *spellings} for surface in surfaces):
        raise AssertionError("The credential appeared on a captured public or persistence surface.")
