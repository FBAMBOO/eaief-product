"""Govern external tool calls from admitted intent through independently observed receipt."""

from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from functools import wraps
from typing import Any, Concatenate, Literal, ParamSpec

import anyio
from pydantic import JsonValue, SecretStr

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    BudgetRefused,
    ConfigurationError,
    EAIEFError,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    SecretUnavailable,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.refs import Ref
from eaief.kernel.secrets import SecretProvider, resolve_secret
from eaief.model import (
    ActionIntent,
    BudgetObservation,
    Capability,
    Evidence,
    Execution,
    JsonObject,
    Lease,
    PolicyDecision,
    Receipt,
    ReconcileExecution,
    RequestCompensation,
    RequestExecution,
    Reservation,
)
from eaief.model.payloads import validate_instance
from eaief.model.policy import reference
from eaief.model.state_machines import ExecutionState as State
from eaief.ports import SecurityUnit, transaction
from eaief.ports.action_storage import ActionClaims, ActionLink, TargetClaimBusy, action_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.tool_dispatch import (
    BindableTool,
    Discoverable,
    ToolAuthorityError,
    ToolOutcomeUnknown,
    ToolPhase,
    ToolTargetRefused,
    ToolUnsupported,
)
from eaief.services.approvals import ApprovalDecisions
from eaief.services.budget import BudgetLedger
from eaief.services.capabilities import descriptions_match
from eaief.services.capabilities.requests import permission, plan_notice, require_current
from eaief.services.planning import IntentAdmission, action_digest
from eaief.services.planning.intents import ExecutionAppeared, validation_profile
from eaief.services.planning.service import current_plan, profile_document
from eaief.services.policy.risk import SubmissionRisk

from .basis import erased_basis, withheld
from .discovery import DiscoveryFailure, SchemaGate
from .dispatch import ToolRoute, TransferGate
from .journal import (
    Point,
    acquire,
    advance,
    append_point,
    bind_operation,
    claim_key,
    current_execution,
    execution_ref,
    queue_fence,
    require_fence,
)
from .reports import definite_refusal, tool_report


@dataclass(frozen=True)
class Subject:
    intent: ActionIntent
    cap: Capability
    route: ToolRoute

    @property
    def risk(self) -> SubmissionRisk:
        return SubmissionRisk(
            self.cap.effect,
            self.intent.data_classification or "",
            self.intent.scope or "",
            self.route.minimum_classification,
            self.route.minimum_scope,
        )

    @property
    def claim(self) -> str:
        return claim_key(self.intent, self.route.domain)


@dataclass(frozen=True)
class PreparedCall:
    tool: BindableTool
    secrets: Mapping[str, SecretStr]
    holds: tuple[Reservation, ...]
    egress: PolicyDecision
    discovery: JsonObject | None = None

    def detail(self, **values: JsonValue) -> JsonObject:
        """Attach only the redacted discovery outcome to this journal detail."""
        return JsonObject((self.discovery.unpack() if self.discovery else {}) | values)


@dataclass(frozen=True)
class Assessment:
    """An admitted intent and its evaluated submission risk. No submission authority is reserved."""

    target: Ref
    intent: ActionIntent
    decision: PolicyDecision
    risk: str


QueueCheck = Callable[[SecurityUnit, PolicyDecision], Awaitable[None]]


P = ParamSpec("P")


def _shown(
    call: Callable[Concatenate["ExecutionBroker", RequestContext, P], Awaitable[Execution]],
) -> Callable[Concatenate["ExecutionBroker", RequestContext, P], Coroutine[Any, Any, Execution]]:
    """What a caller may see (229.36). Inside the broker the stored revision is used, reply included."""

    @wraps(call)
    async def shown(
        broker: "ExecutionBroker", ctx: RequestContext, /, *args: P.args, **kwargs: P.kwargs
    ) -> Execution:
        row = await call(broker, ctx, *args, **kwargs)
        if row.output is None:
            return row
        async with transaction(broker.policy.store, ctx, write=False) as unit:
            return withheld(row) if await erased_basis(unit, row.plan) else row

    return shown


class ExecutionBroker:
    """The sole service that invokes bound Tool methods."""

    def __init__(
        self,
        admission: IntentAdmission,
        routes: Mapping[tuple[Ref, Ref], ToolRoute],
        *,
        secrets: Mapping[str, SecretProvider],
        after_commit: Callable[[Point], None] | None = None,
    ) -> None:
        self.admission = admission
        self.registry = admission.planning.registry
        self.policy = admission.policy
        self.routes = dict(routes)
        self.session = self.policy.ids.new("own")
        self.secrets = dict(secrets)
        self.budgets = BudgetLedger(self.policy)
        self.approvals = ApprovalDecisions(self.policy)
        self.after_commit = after_commit
        if not isinstance(self.policy.store, ActionClaims):
            raise ConfigurationError("Governed execution requires cross-process target claims.")
        self.claims = self.policy.store

    def _committed(self, point: Point) -> None:
        if self.after_commit is not None:
            self.after_commit(point)

    @_shown
    async def read(self, ctx: RequestContext, target: Ref) -> Execution:
        """The current revision, without the tool's reply once the basis of its plan is erased."""
        return await self._read(ctx, target)

    async def _read(self, ctx: RequestContext, target: Ref) -> Execution:
        permit = await permission(self.policy, ctx, "execution.read", target)
        async with transaction(self.policy.store, ctx, write=False) as unit:
            await require_current(unit, ctx, (permit,))
            row = await current_execution(unit, target)
        see = await permission(self.policy, ctx, "intent.read", row.intent)
        async with transaction(self.policy.store, ctx, write=False) as unit:
            await require_current(unit, ctx, (permit, see))
            return await current_execution(unit, target)

    async def _subject(self, ctx: RequestContext, ref: Ref) -> Subject:
        read = await permission(self.policy, ctx, "intent.read", ref)
        async with transaction(self.policy.store, ctx, write=False) as unit:
            await require_current(unit, ctx, (read,))
            intent = await (await unit.repository(ActionIntent)).get(ref)
        cap = await self.registry.resolve(ctx, intent.capability)
        route = self.routes.get((intent.capability, intent.target))
        if route is None or route.destination.tenant != ctx.tenant:
            raise ConfigurationError(
                "The capability has no configured destination for this target."
            )
        return Subject(intent, cap, route)

    async def assess(
        self, ctx: RequestContext, command: RequestExecution
    ) -> Assessment | Execution:
        """Evaluate a validated action before seeking approval, without allocating an execution."""
        admitted = await self.admission.admit(ctx, command)
        if admitted.kind == "execution":
            return await self.read(ctx, admitted)
        subject = await self._subject(ctx, admitted)
        validate_instance(subject.cap.input_schema, subject.intent.parameters.unpack())
        ranks: list[str] = []
        decision = await self.policy.enforce(
            ctx,
            "tool.submit",
            admitted,
            submission=replace(subject.risk, observe=ranks.append),
            bind_identity=True,
        )
        if not ranks or decision.effect == "deny":
            raise PolicyDenied()
        return Assessment(admitted, subject.intent, decision, ranks[-1])

    async def queue(
        self, ctx: RequestContext, command: RequestExecution, *, check: QueueCheck | None = None
    ) -> Execution:
        """An optional caller fence can refuse publication, never authorize it."""
        return await self._queue(ctx, command, check=check)

    async def _queue(
        self,
        ctx: RequestContext,
        command: RequestExecution,
        *,
        compensates: Ref | None = None,
        compensation_permit: PolicyDecision | None = None,
        parent_lease: Lease | None = None,
        check: QueueCheck | None = None,
    ) -> Execution:
        try:
            admitted = await self.admission.admit(ctx, command)
        except ExecutionAppeared:
            # Only the initial attachment can change this immutable slot.
            admitted = await self.admission.admit(ctx, command)
        if admitted.kind == "execution":
            existing = await self.read(ctx, admitted)
            if compensates is not None and existing.compensates != compensates:
                raise StorageConflict("The key belongs to a different compensation.")
            return existing
        subject = await self._subject(ctx, admitted)
        validate_instance(subject.cap.input_schema, subject.intent.parameters.unpack())
        row: Execution | None = None
        created = False
        conflict: StorageConflict | None = None
        original_read = (
            (await permission(self.policy, ctx, "execution.read", compensates))
            if compensates
            else None
        )

        async def publish(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
            nonlocal row, created, conflict
            data = await action_data(unit)
            prior = await data.get("intent-execution", admitted.id, admitted.revision)
            if prior is not None:
                # Re-enter the independent read boundary after commit.
                row = await current_execution(unit, prior.target)
                if compensates is not None and row.compensates != compensates:
                    conflict = StorageConflict("The key belongs to a different compensation.")
                    return JsonObject({"operation_outcome": "refused", "reason": conflict.code})
                return JsonObject({"replayed": True})
            if check is not None:
                try:
                    async with unit.savepoint():
                        await check(unit, decision)
                except StorageConflict as error:
                    conflict = error
                    return JsonObject({"operation_outcome": "refused", "reason": error.code})
            original = None
            if compensates:
                await require_current(unit, ctx, (compensation_permit, original_read))
                original = await current_execution(unit, compensates)
                await self._receipt(unit, original)
                if original.state in (State.EFFECT_MISMATCH, State.MANUAL):
                    if parent_lease is None:
                        raise StorageConflict("Linking a mutable original requires its fence.")
                    await require_fence(unit, original, parent_lease, self.policy.clock.now())
            if compensates and await data.compensation(compensates.id) is not None:
                conflict = StorageConflict("The original already has a live compensation.")
                return JsonObject(
                    {
                        "operation_outcome": "refused",
                        "reason": conflict.code,
                        "original": asdict(compensates),
                    }
                )
            now = self.policy.clock.now()
            fence = await queue_fence(
                unit, self.policy, ctx, subject.claim, subject.route.lease_seconds
            )
            row = Execution(
                id=self.policy.ids.new("exe"),
                tenant=ctx.tenant,
                revision=1,
                created_by=ctx.principal,
                created_at=now,
                intent=admitted,
                plan=subject.intent.plan,
                decision=reference(decision),
                approvals=(),
                state=State.QUEUED,
                idempotency_key=subject.intent.idempotency_key,
                fence=fence,
                compensates=compensates,
            )
            await append_point(
                self.policy,
                unit,
                ctx,
                decision,
                Point.QUEUED,
                row,
                previous=None,
                detail=JsonObject({}),
            )
            await data.append(
                "intent-execution",
                admitted.id,
                ActionLink(admitted.revision, execution_ref(row), JsonObject({})),
            )
            if compensates is not None:
                queued = row
                row = advance(queued, ctx, now, State.QUEUED)
                await append_point(
                    self.policy,
                    unit,
                    ctx,
                    decision,
                    Point.COMPENSATION_LINKED,
                    row,
                    previous=queued,
                    detail=JsonObject({"original": asdict(compensates)}),
                )
                old_child = await data.latest("execution-compensation", compensates.id)
                await data.append(
                    "execution-compensation",
                    compensates.id,
                    ActionLink(
                        old_child.sequence + 1 if old_child else 1,
                        execution_ref(row),
                        JsonObject({}),
                    ),
                )
            if original is not None and original.state in (State.EFFECT_MISMATCH, State.MANUAL):
                assert compensation_permit is not None
                parent = advance(original, ctx, now, State.COMPENSATING)
                await append_point(
                    self.policy,
                    unit,
                    ctx,
                    compensation_permit,
                    Point.COMPENSATION_LINKED,
                    parent,
                    previous=original,
                    detail=JsonObject({"child": asdict(execution_ref(row))}),
                )
            await data.append(
                "execution-session",
                row.id,
                ActionLink(
                    1, execution_ref(row), JsonObject({"session": self.session, "cutoff": 0})
                ),
            )
            # A task finds the executions of its earlier plans through this edge (#114).
            await (await knowledge_data(unit)).link({row.plan}, execution_ref(row))
            created = True
            return JsonObject({"execution": asdict(execution_ref(row))})

        await self.policy.enforce(
            ctx,
            "tool.submit",
            admitted,
            submission=subject.risk,
            bind_identity=True,
            publish_governed=publish,
        )
        if conflict is not None:
            raise conflict
        if row is None:
            raise PolicyDenied()
        if created:
            self._committed(Point.QUEUED)
            if compensates is not None:
                self._committed(Point.COMPENSATION_LINKED)
        return await self.read(ctx, execution_ref(row))

    async def request(
        self,
        ctx: RequestContext,
        command: RequestExecution,
        approval: Ref | None = None,
        *,
        check: QueueCheck | None = None,
    ) -> Execution:
        row = await self.queue(ctx, command, check=check)
        if row.state != State.QUEUED:
            return row
        if check is not None:
            try:
                async with transaction(self.policy.store, ctx, write=False) as unit:
                    permit = await (await unit.repository(PolicyDecision)).get(row.decision)
                    await check(unit, permit)
            except Exception:
                # The queued revision is already durable. A failed check of any
                # kind withholds submission. If withdrawal itself cannot be
                # confirmed, leave the task at dispatch for fenced recovery.
                try:
                    return await self.cancel(ctx, execution_ref(row))
                except Exception as error:
                    raise StorageConflict("Queue withdrawal requires recovery.") from error
        return await self.submit(ctx, execution_ref(row), approval)

    async def _lease(
        self, ctx: RequestContext, row: Execution, subject: Subject, decision: PolicyDecision
    ) -> tuple[Execution, Lease]:
        async with transaction(self.policy.store, ctx) as unit:
            await require_current(unit, ctx, (decision,))
            head = await current_execution(unit, execution_ref(row))
            if head != row:
                raise StorageConflict("Execution ownership has changed.")
            lease = await acquire(
                unit,
                self.policy,
                ctx,
                subject.claim,
                self.policy.ids.new("own"),
                subject.route.lease_seconds,
            )
            updated = advance(
                row,
                ctx,
                self.policy.clock.now(),
                row.state,
                owner=lease.holder,
                fence=lease.fence,
                lease_expires_at=lease.expires_at.isoformat(),
            )
            await append_point(
                self.policy,
                unit,
                ctx,
                decision,
                Point.LEASE_ACQUIRED,
                updated,
                previous=row,
                detail=JsonObject({"resource": asdict(lease.resource)}),
            )
        self._committed(Point.LEASE_ACQUIRED)
        return updated, lease

    async def _record(
        self,
        ctx: RequestContext,
        decision: PolicyDecision,
        row: Execution,
        lease: Lease,
        point: Point,
        state: State,
        detail: JsonObject | None = None,
        *,
        authorize_egress: PolicyDecision | None = None,
        **changes: JsonValue,
    ) -> Execution:
        now = self.policy.clock.now()
        async with transaction(self.policy.store, ctx) as unit:
            if authorize_egress is not None:
                await require_current(unit, ctx, (decision, authorize_egress))
            head = await current_execution(unit, execution_ref(row))
            await require_fence(unit, head, lease, now)
            if head != row:
                raise StorageConflict("The execution head changed before the journal commit.")
            updated = advance(row, ctx, now, state, **changes)
            await append_point(
                self.policy,
                unit,
                ctx,
                decision,
                point,
                updated,
                previous=row,
                detail=detail or JsonObject({}),
            )
        self._committed(point)
        return updated

    async def _session_boundary(self, unit: SecurityUnit, row: Execution) -> int:
        data = await action_data(unit)
        previous = await data.latest("execution-session", row.id)
        if previous is None:
            raise StorageIntegrity("The execution has no admission session.")
        values = previous.document.unpack()
        if values.get("session") == self.session:
            cutoff = values.get("cutoff")
            if type(cutoff) is not int:
                raise StorageIntegrity("Invalid approval resume boundary.")
            return cutoff
        prior = await data.latest("intent-approval", row.intent.id)
        cutoff = prior.sequence if prior is not None else 0
        await data.append(
            "execution-session",
            row.id,
            ActionLink(
                previous.sequence + 1,
                execution_ref(row),
                JsonObject({"session": self.session, "cutoff": cutoff}),
            ),
        )
        return cutoff

    @_shown
    async def resume(self, ctx: RequestContext, target: Ref) -> Execution:
        """Record which requests predate this broker before soliciting fresh approvals."""
        row = await self.read(ctx, target)
        if row.state != State.QUEUED:
            return row
        permit = await self.policy.enforce(ctx, "execution.resume", target, bind_identity=True)
        async with transaction(self.policy.store, ctx) as unit:
            await require_current(unit, ctx, (permit,))
            head = await current_execution(unit, target)
            if head.state == State.QUEUED and await bind_operation(
                unit, ctx, "execution.resume", target, JsonObject({"target": asdict(target)})
            ):
                cutoff = await self._session_boundary(unit, head)
                await self.policy.change_record(
                    unit, ctx, permit, JsonObject({"approval_cutoff": cutoff})
                )
            return head

    async def _prepare(
        self, ctx: RequestContext, row: Execution, subject: Subject, phase: ToolPhase
    ) -> PreparedCall:
        if subject.cap.adapter is None:
            raise ToolUnsupported()
        tool = self.registry.tool(subject.cap.adapter)
        try:
            with anyio.fail_after(subject.route.timeout_seconds):
                observed = await tool.describe(ctx)
        except Exception:
            raise ToolUnsupported() from None
        if not descriptions_match(subject.cap, observed):
            raise ToolUnsupported()
        if phase not in ("submit", "replay") and phase not in (
            subject.cap.supported_operations or ()
        ):
            raise ToolUnsupported()
        if phase not in ("submit", "compensate"):
            validate_instance(subject.cap.input_schema, subject.intent.parameters.unpack())
        egress = await self.policy.enforce(
            ctx,
            "egress.tool",
            subject.route.destination,
            attributes=JsonObject({"classification": subject.intent.data_classification}),
            bind_identity=True,
        )
        references = (
            subject.route.read_credentials
            if phase in ("status", "readback")
            else subject.route.credentials
        )
        credentials = None
        read_secrets: dict[str, SecretStr] = {}
        try:
            with anyio.fail_after(subject.route.timeout_seconds):
                resolved = {
                    name: await resolve_secret(ref, self.secrets)
                    for name, ref in references.items()
                }
                if isinstance(tool, Discoverable):
                    read_secrets = (
                        resolved
                        if phase in ("status", "readback")
                        else {
                            name: await resolve_secret(ref, self.secrets)
                            for name, ref in subject.route.read_credentials.items()
                        }
                    )
                if all(
                    isinstance(value, SecretStr) and value.get_secret_value()
                    for value in (*resolved.values(), *read_secrets.values())
                ):
                    credentials = resolved
        except Exception:
            pass
        if credentials is None:
            raise SecretUnavailable("The configured tool credential is unavailable.")
        charge = subject.route.charge
        if charge.unit != subject.cap.cost_unit:
            raise BudgetRefused("stage", charge.dimension)
        call_ctx = replace(
            ctx, request_id=digest({"execution": row.id, "revision": row.revision, "phase": phase})
        )
        expires = self.policy.clock.now() + timedelta(seconds=subject.route.timeout_seconds)
        holds = await self.budgets.reserve(
            call_ctx,
            subject.intent.task,
            subject.route.stage,
            (charge,),
            expires,
            consumes=frozenset({charge.dimension}),
        )
        prepared = PreparedCall(tool, credentials, holds, egress)
        if not isinstance(tool, Discoverable):
            return prepared
        try:
            if row.lease_expires_at is None:
                raise ToolAuthorityError()
            gate = SchemaGate(
                self.policy.clock, ctx, min(expires, row.lease_expires_at), read_secrets
            )
            return replace(prepared, discovery=await gate.check(tool, subject.cap))
        except BaseException:
            with anyio.CancelScope(shield=True):
                await self._settle(ctx, subject, prepared, dispatched=False)
            raise

    async def _settle(
        self, ctx: RequestContext, subject: Subject, call: PreparedCall, *, dispatched: bool
    ) -> None:
        charge = subject.route.charge
        quantity = (
            charge
            if dispatched
            else type(charge)(
                dimension=charge.dimension,
                unit=charge.unit,
                value="0" if charge.dimension == "cost" else 0,
            )
        )
        for hold in call.holds:
            settle_ctx = replace(ctx, request_id=digest({"settlement": hold.id}))
            await self.budgets.settle(
                settle_ctx,
                subject.intent.task,
                hold.id,
                BudgetObservation(basis="actual", quantity=quantity),
            )

    async def _release(self, ctx: RequestContext, lease: Lease) -> None:
        async with transaction(self.policy.store, ctx) as unit:
            try:
                await (await unit.leases()).release(lease)
            except StorageConflict:
                pass

    @_shown
    async def submit(
        self, ctx: RequestContext, target: Ref, approval: Ref | None = None
    ) -> Execution:
        row = await self.read(ctx, target)
        if row.state != State.QUEUED:
            return row
        subject = await self._subject(ctx, row.intent)
        denied: PolicyDenied | None = None
        try:
            permit = await self.policy.enforce(
                ctx, "tool.submit", row.intent, submission=subject.risk, bind_identity=True
            )
        except PolicyDenied as refusal:
            if ctx.principal != subject.intent.created_by:
                raise
            # Record the original requester's lost permission on the existing
            # queue entry. A reader cannot stop somebody else's queued execution.
            denied = refusal
            permit = await self.policy.enforce(ctx, "execution.read", target, bind_identity=True)
        try:
            async with self.claims.target_claim(subject.claim):
                row = await self._read(ctx, target)
                if row.state != State.QUEUED:
                    return row
                async with transaction(self.policy.store, ctx) as unit:
                    await require_current(unit, ctx, (permit,))
                    await bind_operation(
                        unit,
                        ctx,
                        "execution.submit",
                        target,
                        JsonObject({"approval": asdict(approval) if approval else None}),
                    )
                row, lease = await self._lease(ctx, row, subject, permit)
                try:
                    if denied is not None:
                        return await self._record(
                            ctx,
                            permit,
                            row,
                            lease,
                            Point.PRE_SUBMIT_STOPPED,
                            State.FAILED_PRE_SUBMIT,
                            JsonObject({"error": denied.code, "decision": denied.decision}),
                        )
                    return await self._submit_owned(ctx, row, subject, lease, permit, approval)
                finally:
                    with anyio.CancelScope(shield=True):
                        await self._release(ctx, lease)
        except TargetClaimBusy:
            return await self.read(ctx, target)

    async def _submit_owned(
        self,
        ctx: RequestContext,
        row: Execution,
        subject: Subject,
        lease: Lease,
        permit: PolicyDecision,
        approval: Ref | None,
    ) -> Execution:
        phase: ToolPhase = "compensate" if row.compensates else "submit"
        try:
            validate_instance(subject.cap.input_schema, subject.intent.parameters.unpack())
        except InvalidValue as error:
            return await self._record(
                ctx,
                permit,
                row,
                lease,
                Point.PRE_SUBMIT_STOPPED,
                State.FAILED_PRE_SUBMIT,
                JsonObject({"error": error.code}),
                reason="schema_invalid",
            )
        try:
            prepared = await self._prepare(ctx, row, subject, phase)
        except DiscoveryFailure as failure:
            if row.compensates is not None:
                return await self._record(
                    ctx, permit, row, lease, Point.PRE_SUBMIT_STOPPED, row.state, failure.detail
                )
            return await self._record(
                ctx,
                permit,
                row,
                lease,
                Point.PRE_SUBMIT_STOPPED,
                State.FAILED_PRE_SUBMIT,
                failure.detail,
                reason="descriptor_mismatch"
                if failure.outcome == "mismatch"
                else "discovery_failed",
            )
        except (BudgetRefused, PolicyDenied, SecretUnavailable, ToolUnsupported) as error:
            reason = (
                "budget_denied"
                if isinstance(error, BudgetRefused)
                else "egress_denied"
                if isinstance(error, PolicyDenied)
                else "secret_unavailable"
                if isinstance(error, SecretUnavailable)
                else "descriptor_mismatch"
            )
            return await self._record(
                ctx,
                permit,
                row,
                lease,
                Point.PRE_SUBMIT_STOPPED,
                State.FAILED_PRE_SUBMIT,
                JsonObject({"error": error.code}),
                reason=reason,
            )
        submit_point = Point.COMPENSATE_AUTHORIZED if row.compensates else Point.SUBMIT_AUTHORIZED
        next_row: Execution | None = None
        deadline = self.policy.clock.now() + timedelta(seconds=subject.route.timeout_seconds)

        async def authorize(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
            nonlocal next_row
            head = await current_execution(unit, execution_ref(row))
            if head != row or head.state != State.QUEUED:
                raise StorageConflict("The queued execution has changed.")
            now = self.policy.clock.now()
            await require_fence(unit, head, lease, now)
            detail = prepared.detail(deadline=deadline.isoformat())
            refusal_reason = "egress_denied"
            try:
                await require_current(unit, ctx, (prepared.egress,))
                refusal_reason = "approval_invalid"
                intent = await (await unit.repository(ActionIntent)).get(head.intent)
                if (
                    intent != subject.intent
                    or action_digest(intent) != intent.action_digest
                    or now >= deadline
                ):
                    raise InvalidValue("The action or submission deadline has changed.")
                await current_plan(unit, intent.plan)
                await profile_document(
                    unit, await validation_profile(unit, intent.plan), ctx.tenant
                )
                initial = await (await unit.repository(PolicyDecision)).get(head.decision)
                if (initial.principal, initial.effect, initial.rules, initial.obligations) != (
                    decision.principal,
                    decision.effect,
                    decision.rules,
                    decision.obligations,
                ):
                    raise InvalidValue("The admitted submission decision has changed.")
                if decision.obligations:
                    if (
                        approval is None
                        or approval.tenant != ctx.tenant
                        or approval.kind != "approval_request"
                    ):
                        raise InvalidValue("A bound approval request is required.")
                    votes = await self.approvals.consume(
                        unit,
                        ctx,
                        approval,
                        intent,
                        decision,
                        cutoff=await self._session_boundary(unit, head),
                    )
                else:
                    votes = ()
                state, point = State.SUBMITTED, submit_point
                changes: dict[str, JsonValue] = {
                    "approvals": [asdict(v) for v in votes],
                    "decision": asdict(reference(decision)),
                }
            except (InvalidValue, MissingRecord, StorageConflict):
                state, point = State.FAILED_PRE_SUBMIT, Point.PRE_SUBMIT_STOPPED
                changes = {"reason": refusal_reason}
            next_row = advance(head, ctx, self.policy.clock.now(), state, **changes)
            await append_point(
                self.policy, unit, ctx, decision, point, next_row, previous=head, detail=detail
            )
            return JsonObject({"execution": asdict(execution_ref(next_row)), "point": point.value})

        try:
            fresh = await self.policy.enforce(
                ctx,
                "tool.submit",
                row.intent,
                submission=subject.risk,
                bind_identity=True,
                publish_governed=authorize,
            )
        except PolicyDenied as denied:
            # A commit acknowledgement can be lost. Dispatch only on a confirmed
            # commit and never turn a durable submission entry into a fresh attempt.
            head = await self._read(ctx, execution_ref(row))
            if head.state != State.QUEUED:
                raise
            await self._settle(ctx, subject, prepared, dispatched=False)
            return await self._record(
                ctx,
                permit,
                row,
                lease,
                Point.PRE_SUBMIT_STOPPED,
                State.FAILED_PRE_SUBMIT,
                prepared.detail(error=denied.code, decision=denied.decision),
            )
        if next_row is None:
            raise StorageIntegrity("The submission transaction returned no execution.")
        if next_row.state == State.FAILED_PRE_SUBMIT:
            self._committed(Point.PRE_SUBMIT_STOPPED)
            await self._settle(ctx, subject, prepared, dispatched=False)
            return next_row
        self._committed(submit_point)
        return await self._send(ctx, subject, next_row, lease, fresh, phase, prepared, deadline)

    async def _send(
        self,
        ctx: RequestContext,
        subject: Subject,
        row: Execution,
        lease: Lease,
        decision: PolicyDecision,
        phase: ToolPhase,
        call: PreparedCall,
        deadline: datetime,
    ) -> Execution:
        gate = TransferGate(
            self.policy, ctx, lease, subject.cap, phase, row, subject.intent, deadline, call.secrets
        )
        point = {
            "submit": Point.SUBMIT_OBSERVED,
            "compensate": Point.COMPENSATE_OBSERVED,
            "replay": Point.REPLAY_OBSERVED,
            "cancel": Point.CANCEL_OBSERVED,
        }[phase]
        state = State.UNKNOWN_EFFECT
        reason: str | None = "transport_uncertain"
        output: JsonObject | None = None
        detail = JsonObject({})
        try:
            result = await gate.dispatch(call.tool)
            output = tool_report(row, result, subject.cap, subject.route.output_bytes, call.secrets)
            if (
                phase != "cancel"
                and isinstance(result, Execution)
                and result.state in (State.ACCEPTED, State.BUSINESS_COMPLETED)
            ):
                state, reason = result.state, None
        except ToolTargetRefused as error:
            if (
                phase in ("submit", "compensate", "replay")
                and gate.transferred
                and definite_refusal(
                    error.evidence,
                    subject.route.definite_refusal,
                    subject.route.output_bytes,
                    call.secrets,
                )
            ):
                state, reason, detail = State.EFFECT_MISMATCH, "target_refused", error.evidence
        except InvalidValue:
            reason = "invalid_result"
        except Exception as error:
            detail = JsonObject(
                {
                    "dispatch_error": error.code
                    if isinstance(error, EAIEFError)
                    else ToolOutcomeUnknown.code
                }
            )
        except BaseException:
            with anyio.CancelScope(shield=True):
                try:
                    await self._unknown(
                        ctx, decision, row, lease, point, JsonObject({"interrupted": True})
                    )
                except StorageConflict:
                    pass  # Recovery belongs to the current holder.
                finally:
                    await self._settle(ctx, subject, call, dispatched=gate.transferred)
            raise
        if state == State.UNKNOWN_EFFECT:
            updated = await self._unknown(
                ctx, decision, row, lease, point, detail, reason=reason or "transport_uncertain"
            )
        else:
            updated = await self._record(
                ctx,
                decision,
                row,
                lease,
                point,
                state,
                detail,
                reason=reason,
                output=output.unpack() if output else None,
            )
        await self._settle(ctx, subject, call, dispatched=gate.transferred)
        if state in (State.ACCEPTED, State.BUSINESS_COMPLETED):
            return await self._observe(ctx, subject, updated, lease, decision, deadline)
        return updated

    async def _unknown(
        self,
        ctx: RequestContext,
        decision: PolicyDecision,
        row: Execution,
        lease: Lease,
        point: Point,
        detail: JsonObject,
        reason: str = "transport_uncertain",
    ) -> Execution:
        state = State.RECONCILING if row.state == State.RECONCILING else State.UNKNOWN_EFFECT
        return await self._record(ctx, decision, row, lease, point, state, detail, reason=reason)

    async def _unresolved(
        self,
        ctx: RequestContext,
        decision: PolicyDecision,
        row: Execution,
        lease: Lease,
        subject: Subject,
        *,
        unsupported: bool,
    ) -> Execution:
        if row.state not in (State.UNKNOWN_EFFECT, State.RECONCILING):
            row = await self._unknown(
                ctx,
                decision,
                row,
                lease,
                Point.RECONCILE_STARTED,
                JsonObject({}),
                reason="readback_unavailable",
            )
        if row.state == State.UNKNOWN_EFFECT:
            row = await self._record(
                ctx, decision, row, lease, Point.RECONCILE_STARTED, State.RECONCILING
            )
        async with transaction(self.policy.store, ctx, write=False) as reader:
            seen = await (await action_data(reader)).latest(
                "execution-point-" + Point.READBACK_OBSERVED.value, row.id
            )
        if unsupported or (seen is not None and seen.sequence >= subject.route.observation_limit):
            return await self._record(
                ctx,
                decision,
                row,
                lease,
                Point.SETTLED,
                State.MANUAL,
                reason="readback_unavailable",
            )
        return row

    async def _observe(
        self,
        ctx: RequestContext,
        subject: Subject,
        row: Execution,
        lease: Lease,
        decision: PolicyDecision,
        submission_deadline: datetime,
    ) -> Execution:
        try:
            call = await self._prepare(ctx, row, subject, "readback")
        except (DiscoveryFailure, EAIEFError, TimeoutError) as error:
            row = await self._record(
                ctx,
                decision,
                row,
                lease,
                Point.READBACK_OBSERVED,
                row.state,
                error.detail
                if isinstance(error, DiscoveryFailure)
                else JsonObject({"available": False}),
                reason="readback_unavailable",
            )
            return await self._unresolved(
                ctx, decision, row, lease, subject, unsupported=isinstance(error, ToolUnsupported)
            )
        authorized = await self._record(
            ctx,
            decision,
            row,
            lease,
            Point.READBACK_AUTHORIZED,
            row.state,
            call.detail(),
            authorize_egress=call.egress,
        )
        end = self.policy.clock.now() + timedelta(seconds=subject.route.timeout_seconds)
        gate = TransferGate(
            self.policy,
            ctx,
            lease,
            subject.cap,
            "readback",
            authorized,
            subject.intent,
            end,
            call.secrets,
        )
        try:
            result = await gate.dispatch(call.tool)
            if (
                not isinstance(result, Receipt)
                or result.execution != execution_ref(authorized)
                or result.tenant != ctx.tenant
                or not result.evidence
                or len(result.model_dump_json().encode("utf-8")) > subject.route.output_bytes
                or not authorized.created_at <= result.observed_at <= self.policy.clock.now()
            ):
                raise ToolOutcomeUnknown()
            absent = result.comparison == "absent"
            if absent and (
                not subject.route.authoritative_absence or result.observed_at <= submission_deadline
            ):
                raise ToolOutcomeUnknown()
            now = self.policy.clock.now()
            async with transaction(self.policy.store, ctx) as unit:
                head = await current_execution(unit, execution_ref(authorized))
                await require_fence(unit, head, lease, now)
                if head != authorized:
                    raise StorageConflict("Readback lost its execution revision.")
                for evidence in result.evidence:
                    await (await unit.repository(Evidence)).get(evidence)
                comparison: Literal["absent", "match", "different"] = (
                    "absent"
                    if absent
                    else "match"
                    if result.effect_digest == subject.intent.expected_effect
                    else "different"
                )
                receipt = Receipt(
                    id=self.policy.ids.new("rcp"),
                    created_at=now,
                    created_by=ctx.principal,
                    tenant=ctx.tenant,
                    revision=1,
                    execution=execution_ref(head),
                    observed_at=result.observed_at,
                    effect_digest=result.effect_digest,
                    evidence=result.evidence,
                    expected_effect=subject.intent.expected_effect,
                    comparison=comparison,
                )
                await (await unit.repository(Receipt)).append(receipt, 0)
                ref = Ref("receipt", receipt.id, 1, ctx.tenant)
                data = await action_data(unit)
                last = await data.latest("execution-receipt", head.id)
                await data.append(
                    "execution-receipt",
                    head.id,
                    ActionLink(last.sequence + 1 if last else 1, ref, JsonObject({})),
                )
                await plan_notice(
                    self.policy,
                    unit,
                    ctx,
                    "eaief.receipt.observed.v1",
                    ref,
                    decision,
                    execution_ref(head),
                    source="urn:eaief:execution",
                )
                observation_state = (
                    State.BUSINESS_COMPLETED
                    if comparison == "match" and head.state == State.ACCEPTED
                    else head.state
                )
                observed = advance(head, ctx, now, observation_state)
                await append_point(
                    self.policy,
                    unit,
                    ctx,
                    decision,
                    Point.READBACK_OBSERVED,
                    observed,
                    previous=head,
                    detail=JsonObject({"receipt": asdict(ref)}),
                )
                head = observed
                final = advance(
                    head,
                    ctx,
                    now,
                    State.VERIFIED if comparison == "match" else State.EFFECT_MISMATCH,
                    reason=None
                    if comparison == "match"
                    else "no_effect_observed"
                    if absent
                    else "effect_differs",
                )
                await append_point(
                    self.policy,
                    unit,
                    ctx,
                    decision,
                    Point.SETTLED,
                    final,
                    previous=head,
                    detail=JsonObject({"receipt": asdict(ref)}),
                )
        except StorageConflict:
            raise
        except Exception:
            row = await self._record(
                ctx,
                decision,
                authorized,
                lease,
                Point.READBACK_OBSERVED,
                authorized.state,
                reason="readback_unavailable",
            )
            return await self._unresolved(ctx, decision, row, lease, subject, unsupported=False)
        finally:
            with anyio.CancelScope(shield=True):
                await self._settle(ctx, subject, call, dispatched=gate.transferred)
        self._committed(Point.READBACK_OBSERVED)
        self._committed(Point.SETTLED)
        return final

    async def _submission_deadline(self, ctx: RequestContext, row: Execution) -> datetime:
        async with transaction(self.policy.store, ctx, write=False) as reader:
            data = await action_data(reader)
            point = Point.COMPENSATE_AUTHORIZED if row.compensates else Point.SUBMIT_AUTHORIZED
            original = await data.latest("execution-point-" + point.value, row.id)
            replay = await data.latest("execution-point-" + Point.REPLAY_AUTHORIZED.value, row.id)
            entry = replay or original
            deadline = entry.document.unpack().get("deadline") if entry is not None else None
            if not isinstance(deadline, str):
                raise StorageIntegrity("The execution lacks its submission deadline.")
            return datetime.fromisoformat(deadline)

    async def _status(
        self,
        ctx: RequestContext,
        subject: Subject,
        row: Execution,
        lease: Lease,
        permit: PolicyDecision,
    ) -> Execution:
        if "status" not in (subject.cap.supported_operations or ()):
            return row
        try:
            call = await self._prepare(ctx, row, subject, "status")
        except DiscoveryFailure as failure:
            return await self._record(
                ctx, permit, row, lease, Point.STATUS_OBSERVED, row.state, failure.detail
            )
        except (EAIEFError, TimeoutError):
            return await self._record(
                ctx,
                permit,
                row,
                lease,
                Point.STATUS_OBSERVED,
                row.state,
                JsonObject({"available": False}),
            )
        authorized = await self._record(
            ctx,
            permit,
            row,
            lease,
            Point.STATUS_AUTHORIZED,
            row.state,
            call.detail(),
            authorize_egress=call.egress,
        )
        gate = TransferGate(
            self.policy,
            ctx,
            lease,
            subject.cap,
            "status",
            authorized,
            subject.intent,
            self.policy.clock.now() + timedelta(seconds=subject.route.timeout_seconds),
            call.secrets,
        )
        try:
            report = await gate.dispatch(call.tool)
            if not isinstance(report, Execution):
                raise ToolOutcomeUnknown()
            tool_report(authorized, report, subject.cap, subject.route.output_bytes, call.secrets)
            state = (
                report.state
                if authorized.state == State.RECONCILING
                and report.state in (State.BUSINESS_COMPLETED, State.ACCEPTED)
                else authorized.state
            )
            details = JsonObject({"available": True})
        except Exception:
            state = authorized.state
            details = JsonObject({"available": False})
        finally:
            with anyio.CancelScope(shield=True):
                await self._settle(ctx, subject, call, dispatched=gate.transferred)
        return await self._record(
            ctx, permit, authorized, lease, Point.STATUS_OBSERVED, state, details
        )

    @_shown
    async def reconcile(
        self, ctx: RequestContext, command: ReconcileExecution, *, replay: bool = False
    ) -> Execution:
        row = await self.read(ctx, command.execution)
        permit = await self.policy.enforce(
            ctx, "execution.reconcile", command.execution, bind_identity=True
        )
        if command.tenant != ctx.tenant:
            raise MissingRecord("The execution is unavailable.")
        subject = await self._subject(ctx, row.intent)
        async with self.claims.target_claim(subject.claim):
            row = await self._read(ctx, command.execution)
            async with transaction(self.policy.store, ctx) as unit:
                await require_current(unit, ctx, (permit,))
                begin = await bind_operation(
                    unit,
                    ctx,
                    "execution.reconcile",
                    command.execution,
                    JsonObject({"command": command.model_dump(mode="json"), "replay": replay}),
                    command.idempotency_key,
                )
                if begin:
                    await self.policy.change_record(
                        unit, ctx, permit, JsonObject({"requested": row.id, "replay": replay})
                    )
            if not begin or row.state not in (
                State.SUBMITTED,
                State.UNKNOWN_EFFECT,
                State.RECONCILING,
                State.ACCEPTED,
                State.BUSINESS_COMPLETED,
                State.COMPENSATING,
            ):
                return row
            row, lease = await self._lease(ctx, row, subject, permit)
            try:
                if row.state == State.COMPENSATING:
                    return await self._complete_compensation(ctx, row, lease, permit)
                deadline = await self._submission_deadline(ctx, row)
                if row.state == State.SUBMITTED:
                    row = await self._unknown(
                        ctx,
                        permit,
                        row,
                        lease,
                        Point.COMPENSATE_OBSERVED if row.compensates else Point.SUBMIT_OBSERVED,
                        JsonObject({"recovered": True}),
                    )
                if row.state == State.UNKNOWN_EFFECT:
                    row = await self._record(
                        ctx, permit, row, lease, Point.RECONCILE_STARTED, State.RECONCILING
                    )
                row = await self._status(ctx, subject, row, lease, permit)
                row = await self._observe(ctx, subject, row, lease, permit, deadline)
                if replay and row.state == State.RECONCILING:
                    return await self._replay(ctx, row, subject, lease)
                return row
            finally:
                with anyio.CancelScope(shield=True):
                    await self._release(ctx, lease)

    async def _replay(
        self, ctx: RequestContext, row: Execution, subject: Subject, lease: Lease
    ) -> Execution:
        if not subject.cap.supports_idempotency or row.compensates is not None:
            raise ToolAuthorityError()
        async with transaction(self.policy.store, ctx, write=False) as unit:
            used = await (await action_data(unit)).latest(
                "execution-point-" + Point.REPLAY_AUTHORIZED.value, row.id
            )
            original = await (await unit.repository(PolicyDecision)).get(row.decision)
        if (used.sequence if used else 0) >= subject.route.replay_limit:
            return row
        decision = await self.policy.enforce(
            ctx, "tool.submit", row.intent, submission=subject.risk, bind_identity=True
        )
        if (decision.principal, decision.effect, decision.rules, decision.obligations) != (
            original.principal,
            original.effect,
            original.rules,
            original.obligations,
        ):
            raise PolicyDenied()
        try:
            call = await self._prepare(ctx, row, subject, "replay")
        except DiscoveryFailure as failure:
            return await self._record(
                ctx, decision, row, lease, Point.REPLAY_OBSERVED, row.state, failure.detail
            )
        deadline = self.policy.clock.now() + timedelta(seconds=subject.route.timeout_seconds)
        authorized = await self._record(
            ctx,
            decision,
            row,
            lease,
            Point.REPLAY_AUTHORIZED,
            row.state,
            call.detail(deadline=deadline.isoformat()),
            authorize_egress=call.egress,
        )
        return await self._send(ctx, subject, authorized, lease, decision, "replay", call, deadline)

    async def recover(self, ctx: RequestContext, limit: int) -> tuple[Execution, ...]:
        if limit < 1:
            raise InvalidValue("Recovery requires a positive page size.")
        tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
        permit = await permission(self.policy, ctx, "execution.recover", tenant)
        pending: list[str] = []
        async with transaction(self.policy.store, ctx, write=False) as unit:
            await require_current(unit, ctx, (permit,))
            data = await action_data(unit)
            for state in (
                State.SUBMITTED,
                State.UNKNOWN_EFFECT,
                State.RECONCILING,
                State.COMPENSATING,
                State.ACCEPTED,
                State.BUSINESS_COMPLETED,
            ):
                pending.extend(
                    await data.due(state.value, self.policy.clock.now(), limit - len(pending))
                )
                if len(pending) == limit:
                    break
        result = []
        for identifier in pending:
            ref = Ref("execution", identifier, 1, ctx.tenant)
            key = self.policy.ids.new("cmd")
            command = ReconcileExecution(
                id=key,
                created_at=self.policy.clock.now(),
                created_by=ctx.principal,
                tenant=ctx.tenant,
                revision=1,
                idempotency_key=key,
                execution=ref,
                reason="Resume an expired execution.",
            )
            try:
                result.append(await self.reconcile(replace(ctx, request_id=key), command))
            except StorageConflict:
                continue
        return tuple(result)

    @_shown
    async def cancel(self, ctx: RequestContext, target: Ref) -> Execution:
        row = await self.read(ctx, target)
        decision = await self.policy.enforce(ctx, "execution.cancel", target, bind_identity=True)
        subject = await self._subject(ctx, row.intent)
        async with self.claims.target_claim(subject.claim):
            row = await self._read(ctx, target)
            async with transaction(self.policy.store, ctx) as reader:
                await require_current(reader, ctx, (decision,))
                await bind_operation(
                    reader, ctx, "execution.cancel", target, JsonObject({"target": asdict(target)})
                )
                prior = await (await action_data(reader)).latest(
                    "execution-point-" + Point.CANCEL_AUTHORIZED.value, row.id
                )
            if prior or row.state not in (
                State.QUEUED,
                State.SUBMITTED,
                State.ACCEPTED,
                State.BUSINESS_COMPLETED,
                State.RECONCILING,
                State.UNKNOWN_EFFECT,
            ):
                return row
            row, lease = await self._lease(ctx, row, subject, decision)
            try:
                if row.state == State.QUEUED:
                    return await self._record(
                        ctx,
                        decision,
                        row,
                        lease,
                        Point.CANCEL_OBSERVED,
                        State.CANCELLED_BEFORE_SUBMIT,
                    )
                try:
                    call = await self._prepare(ctx, row, subject, "cancel")
                except DiscoveryFailure as failure:
                    return await self._record(
                        ctx, decision, row, lease, Point.CANCEL_OBSERVED, row.state, failure.detail
                    )
                if row.state == State.UNKNOWN_EFFECT:
                    row = await self._record(
                        ctx, decision, row, lease, Point.RECONCILE_STARTED, State.RECONCILING
                    )
                row = await self._record(
                    ctx,
                    decision,
                    row,
                    lease,
                    Point.CANCEL_AUTHORIZED,
                    row.state,
                    call.detail(),
                    authorize_egress=call.egress,
                )
                deadline = self.policy.clock.now() + timedelta(
                    seconds=subject.route.timeout_seconds
                )
                row = await self._send(ctx, subject, row, lease, decision, "cancel", call, deadline)
                if row.state == State.UNKNOWN_EFFECT:
                    row = await self._record(
                        ctx, decision, row, lease, Point.RECONCILE_STARTED, State.RECONCILING
                    )
                return await self._observe(
                    ctx, subject, row, lease, decision, await self._submission_deadline(ctx, row)
                )
            finally:
                with anyio.CancelScope(shield=True):
                    await self._release(ctx, lease)

    async def disposition(self, ctx: RequestContext, target: Ref) -> State:
        original = await self.read(ctx, target)
        permit = await permission(self.policy, ctx, "execution.read", target)
        async with transaction(self.policy.store, ctx, write=False) as unit:
            await require_current(unit, ctx, (permit,))
            data = await action_data(unit)
            linked = await data.latest("execution-compensation", original.id)
            if linked is None:
                manual = await data.get("compensation-manual", original.id, 1)
                return State.MANUAL if manual else original.state
        child = await self.read(ctx, linked.target)
        if child.compensates is None or child.compensates.id != original.id:
            raise StorageIntegrity("The compensation does not match the original.")
        if child.state == State.VERIFIED:
            async with transaction(self.policy.store, ctx, write=False) as reader:
                await self._receipt(reader, child, match=True)
            return State.COMPENSATED
        return child.state

    async def _complete_compensation(
        self, ctx: RequestContext, row: Execution, lease: Lease, permit: PolicyDecision
    ) -> Execution:
        state = await self.disposition(ctx, execution_ref(row))
        if state == State.COMPENSATED:
            return await self._record(ctx, permit, row, lease, Point.SETTLED, State.COMPENSATED)
        if state in (State.MANUAL, State.EFFECT_MISMATCH, State.FAILED_PRE_SUBMIT):
            return await self._record(ctx, permit, row, lease, Point.SETTLED, State.MANUAL)
        # An uncertain child keeps its own unknown/reconciling journal. The
        # original remains compensating until the child's readback settles it.
        return row

    @staticmethod
    async def _receipt(unit: SecurityUnit, row: Execution, *, match: bool = False) -> Receipt:
        record = await (await action_data(unit)).latest("execution-receipt", row.id)
        if record is None:
            raise InvalidValue("Compensation requires a receipt that shows an effect.")
        receipt = await (await unit.repository(Receipt)).get(record.target)
        if (
            receipt.execution.id != row.id
            or receipt.comparison not in ("match", "different")
            or (match and receipt.comparison != "match")
        ):
            raise InvalidValue("The receipt does not establish the required effect.")
        return receipt

    @_shown
    async def compensation(
        self,
        ctx: RequestContext,
        command: RequestCompensation,
        *,
        approval: Ref | None = None,
        submit: bool = True,
    ) -> Execution:
        original = await self.read(ctx, command.execution)
        decision = await self.policy.enforce(
            ctx, "execution.compensate", command.execution, bind_identity=True
        )
        if command.tenant != ctx.tenant or command.compensation.tenant != ctx.tenant:
            raise MissingRecord("The original is unavailable.")
        subject = await self._subject(ctx, original.intent)
        async with transaction(self.policy.store, ctx) as unit:
            await require_current(unit, ctx, (decision,))
            await self._receipt(unit, original)
            await bind_operation(
                unit,
                ctx,
                "execution.compensate",
                command.execution,
                JsonObject(command.model_dump(mode="json")),
                command.idempotency_key,
            )
            manual = subject.cap.effect == "irreversible_write" or "compensate" not in (
                subject.cap.supported_operations or ()
            )
            if manual:
                data = await action_data(unit)
                if await data.get("compensation-manual", original.id, 1) is None:
                    note = JsonObject({"reason": "compensation_unsupported"})
                    await data.append(
                        "compensation-manual",
                        original.id,
                        ActionLink(1, execution_ref(original), note),
                    )
                    await self.policy.change_record(unit, ctx, decision, note)
        if manual:
            if original.state == State.EFFECT_MISMATCH:
                async with self.claims.target_claim(subject.claim):
                    current = await self._read(ctx, command.execution)
                    if current.state == State.EFFECT_MISMATCH:
                        current, lease = await self._lease(ctx, current, subject, decision)
                        try:
                            return await self._record(
                                ctx,
                                decision,
                                current,
                                lease,
                                Point.SETTLED,
                                State.MANUAL,
                                reason="compensation_unsupported",
                            )
                        finally:
                            await self._release(ctx, lease)
                    return current
            return original
        if command.compensation.idempotency_key == original.idempotency_key:
            raise InvalidValue("Compensation requires its own idempotency key.")
        execution = RequestExecution(
            **command.model_dump(exclude={"kind", "digest", "execution", "compensation", "reason"}),
            intent=command.compensation,
        )
        if original.state in (State.EFFECT_MISMATCH, State.MANUAL):
            async with self.claims.target_claim(subject.claim):
                head = await self._read(ctx, command.execution)
                if head.state in (State.EFFECT_MISMATCH, State.MANUAL):
                    head, lease = await self._lease(ctx, head, subject, decision)
                    try:
                        child = await self._queue(
                            ctx,
                            execution,
                            compensates=command.execution,
                            compensation_permit=decision,
                            parent_lease=lease,
                        )
                    finally:
                        with anyio.CancelScope(shield=True):
                            await self._release(ctx, lease)
                else:
                    child = await self._queue(
                        ctx, execution, compensates=command.execution, compensation_permit=decision
                    )
        else:
            child = await self._queue(
                ctx, execution, compensates=command.execution, compensation_permit=decision
            )
        if not submit:
            return child
        child = await self.submit(ctx, execution_ref(child), approval)
        if original.state in (State.EFFECT_MISMATCH, State.MANUAL, State.COMPENSATING):
            async with self.claims.target_claim(subject.claim):
                head = await self._read(ctx, command.execution)
                if head.state == State.COMPENSATING:
                    head, lease = await self._lease(ctx, head, subject, decision)
                    try:
                        await self._complete_compensation(ctx, head, lease, decision)
                    finally:
                        with anyio.CancelScope(shield=True):
                            await self._release(ctx, lease)
        return child
