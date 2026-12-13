"""Reconstruct a refused action from committed revisions, the audit chain and the outbox."""

import json

from sqlalchemy import select

from eaief.adapters.storage.schema import audit_entries, outbox
from eaief.model import Event, Execution, PolicyAuditRecord, RequestExecution, StageCheckpoint, Task
from eaief.ports import transaction


async def stopped_action(store, ctx, view, expected):
    """Check RUN-16 and RUN-17 independently of the workflow's disposition logic."""
    async with transaction(store, ctx, write=False) as unit:
        assert await (await unit.audit()).verify() > 0
        run = view.operation.run
        assert run is not None and run == view.task.run
        marks = await (await unit.repository(StageCheckpoint)).list()
        dispatch, finish = sorted(
            (m for m in marks if m.run == run and m.stage in ("RUN-16", "RUN-17")),
            key=lambda m: m.sequence,
        )
        assert (dispatch.stage, finish.stage) == ("RUN-16", "RUN-17")
        assert dispatch.next_stage == finish.stage and dispatch.sequence + 1 == finish.sequence
        assert dispatch.outputs[0] == finish.inputs[0]
        edges = []
        # The authorization and the committed workflow change are separate
        # chain entries. Only the first is also written as a record revision.
        audit_query = select(audit_entries.c.wire).where(audit_entries.c.tenant == ctx.tenant)
        audits = [
            PolicyAuditRecord.model_validate_json(wire)
            for wire in (await unit.scope.db.execute(audit_query)).scalars()
            if json.loads(wire).get("action") in ("workflow.stage.committed", "tool.submit")
        ]
        for step in (dispatch, finish):
            assert (
                sum(
                    1
                    for a in audits
                    if a.action == "workflow.stage.committed"
                    and any(ref["id"] == step.id for ref in a.details.unpack().get("records", []))
                )
                == 1
            )
            tasks = await unit.repository(Task)
            ((address, before_digest),) = step.inputs
            after_ref, after_digest = step.outputs[0]
            before = await tasks.get(address)
            after = await tasks.get(after_ref)
            assert before.id == after.id == view.task.id and before.revision + 1 == after.revision
            assert (before.digest, after.digest) == (before_digest, after_digest)
            (event,) = step.events
            query = select(outbox.c.wire).where(
                outbox.c.tenant == ctx.tenant,
                outbox.c.subject == before.id,
                outbox.c.event_id == event.id,
            )
            actual = Event.model_validate_json((await unit.scope.db.execute(query)).scalar_one())
            assert actual.type == f"eaief.task.{before.state}_to_{after.state}.v1"
            edges.append((before.state, after.state))
        assert after == view.task
        target, saved = dispatch.outputs[1]
        if expected == "refused":
            request = await (await unit.repository(RequestExecution)).get(target)
            assert request.digest == saved and request.intent.task.id == after.id
            refusals = [
                row
                for row in audits
                if row.action == "tool.submit"
                and row.details.unpack().get("operation_outcome") == "refused"
            ]
            assert len(refusals) == 1 and refusals[0].actor == ctx.principal
            assert not await (await unit.repository(Execution)).list()
            via = "validating"
        else:
            row = await (await unit.repository(Execution)).get(target)
            assert row.digest == saved and row.state == expected
            assert await (await unit.repository(Execution)).list() == (row,)
            via = "reconciling"
        assert edges == [("executing", via), (via, "blocked")]
