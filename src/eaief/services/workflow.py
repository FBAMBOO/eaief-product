"""Governed workflow transactions and current requester authority for continuation."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict

from eaief.kernel.canonical import digest
from eaief.kernel.context import ControlMode as ControlMode
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError as ConfigurationError
from eaief.kernel.errors import InvalidValue as InvalidValue
from eaief.kernel.errors import StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, Lease, PolicyDecision, RequestEnvelope, Task, WorkflowRun
from eaief.model import TaskState as TaskState
from eaief.model.tasks import TaskOutcome as TaskOutcome
from eaief.model.verification import Disposition as Disposition
from eaief.ports import SecurityUnit
from eaief.ports.storage import require_lease
from eaief.ports.workflow import Settlement
from eaief.ports.workflow_storage import workflow_data
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import Continuation, authority, identity
from eaief.services.requirements.store import Writes
from eaief.services.task_layout import INCOMPATIBLE
from eaief.services.task_settlement import disposition


class WorkflowAccess:
    """Use configured authenticated service contexts, never a cross-tenant store scan."""

    def __init__(self, policy: Enforcement, coordinators: tuple[RequestContext, ...]) -> None:
        if not coordinators or len({c.tenant for c in coordinators}) != len(coordinators):
            raise ConfigurationError(
                "Configure exactly one workflow coordinator per served tenant."
            )
        self.coordinators = coordinators
        self.store, self.clock, self.ids = policy.store, policy.clock, policy.ids
        self._writes = Writes(policy)

    @asynccontextmanager
    async def open(
        self, ctx: RequestContext, action: str, target: Ref, *, write: bool
    ) -> AsyncIterator[tuple[SecurityUnit, PolicyDecision]]:
        if target.tenant != ctx.tenant:
            raise StorageConflict("Workflow unavailable.")
        service = next((c for c in self.coordinators if c.tenant == ctx.tenant), None)
        if service is None:
            raise StorageConflict("Workflow unavailable.")
        # Timer and release writes need the coordinator's own live permit in the same unit.
        permit = None
        if (
            write
            and action in {"cancel", "stage", "signal", "create", "resume"}
            and ctx.principal != service.principal
        ):
            permit = await self._writes.policy.enforce(service, "workflow.coordinate", target)
        async with self._writes.authorised(ctx, "workflow." + action, target, write=write) as entry:
            unit, decision = entry
            if permit is not None:
                current = await authority(unit, service)
                stamp = await (await unit.security()).get("identity-decision", permit.id)
                if (
                    current.caller is None
                    or current.address != permit.policy_epoch
                    or stamp is None
                    or stamp.unpack().get("binding") != current.binding
                ):
                    raise StorageConflict("Workflow coordinator authority changed.")
            yield entry
            if permit is not None:
                await self._writes.policy.change_record(
                    unit,
                    service,
                    permit,
                    JsonObject({"run": target.id, "command_decision": decision.id}),
                )

    async def requester(
        self, run: Ref, lease: Lease, expected: WorkflowRun, key: str
    ) -> RequestContext:
        """Derive only from the stored requester after the coordinator's own permit and fence."""
        ctx = next((c for c in self.coordinators if c.tenant == run.tenant), None)
        if ctx is None or lease.resource != run:
            raise StorageConflict("Workflow unavailable.")
        async with self.open(ctx, "continue", run, write=False) as (unit, _):
            await require_lease(unit, lease)
            head = await (await workflow_data(unit)).head(run)
            current = await (await unit.repository(WorkflowRun)).get(head)
            if current != expected or current.principal == ctx.principal:
                raise StorageConflict("Workflow requester changed.")
            task = await (await unit.repository(Task)).get(current.task)
            envelope = await (await unit.repository(RequestEnvelope)).get(task.request)
            if envelope.principal != current.principal or envelope.trace_id != current.trace_id:
                raise StorageConflict("Invalid requester binding.")
            derived = Continuation(
                tenant=ctx.tenant,
                principal=current.principal,
                roles=frozenset(),
                attributes={},
                purpose=envelope.purpose,
                request_id=key,
                trace_id=envelope.trace_id,
                control_mode=task.effective_mode or envelope.control_mode,
                run_id=run.id,
                coordinator=ctx.principal,
            )
            # A disabled identity has no authority. The regular stage permit records its denial.
            return await identity(unit, derived) or derived

    async def foreign(self, unit: SecurityUnit, run: WorkflowRun, task: Task) -> Settlement:
        """The cancellation writer needs a recognised layout to act."""
        status = await disposition(unit, run, task)
        if status is None:
            raise StorageConflict(INCOMPATIBLE)
        return status

    async def record(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        decision: PolicyDecision,
        refs: tuple[Ref, ...],
        proof: tuple[tuple[Ref, str], ...] = (),
    ) -> None:
        await self._writes.policy.change_record(
            unit,
            ctx,
            decision,
            JsonObject(
                {
                    "records": [asdict(ref) for ref in refs],
                    **(
                        {
                            "settlement": [
                                {"reference": asdict(ref), "digest": value} for ref, value in proof
                            ]
                        }
                        if proof
                        else {}
                    ),
                    "request_digest": digest(ctx.request_id),
                }
            ),
        )
