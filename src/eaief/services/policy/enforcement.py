"""The single audited decision boundary for service calls."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import ExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cache
from math import isfinite
from time import monotonic
from typing import cast

import anyio
from pydantic import JsonValue

from eaief.kernel.canonical import digest
from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    CommitOutcomeUnknown,
    ConfigurationError,
    InvalidValue,
    OperationTimeout,
    PolicyDenied,
    SnapshotConflict,
    StorageConflict,
    StorageWorkerUnavailable,
)
from eaief.kernel.ids import IdGenerator
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import (
    Event,
    JsonObject,
    PolicyAuditRecord,
    PolicyDecision,
    PolicyRequest,
    Principal,
    RevisionNotice,
    TelemetryPoint,
)
from eaief.model.policy import INACTIVE, Bundle, compiled_bundle, epoch, policy_decision, reference
from eaief.ports import PolicyEngine, SecurityStore, SecurityUnit, Telemetry, transaction
from eaief.ports.security import SecurityState
from eaief.ports.storage import ModelReservationWrite
from eaief.ports.storage_timing import StorageTiming
from eaief.services.policy.risk import SubmissionRisk

MAX_RETRIEVAL_PREPARATIONS = 2

Operation = Callable[[SecurityUnit], Awaitable[JsonObject]]
GovernedWrite = Callable[[SecurityUnit, PolicyDecision], Awaitable[JsonObject]]
RetrievalWrite = Callable[[SecurityUnit, PolicyDecision], Awaitable[JsonObject | None]]


@cache
def _logging_telemetry() -> Telemetry:
    factory = discover_plugins("eaief.telemetry")["logging"].factory
    return cast(Telemetry, factory({}))


@dataclass(frozen=True, slots=True)
class Continuation(RequestContext):
    """A governed workflow continuation, distinguishable from caller-supplied claims."""

    run_id: str
    coordinator: str


def continuation_marker(ctx: RequestContext) -> dict[str, JsonValue]:
    if isinstance(ctx, Continuation):
        return {"workflow_run": ctx.run_id, "workflow_coordinator": ctx.coordinator}
    return {}


async def identity(unit: SecurityUnit, ctx: RequestContext) -> RequestContext | None:
    """Resolve enabled tenant, principal and roles from storage, ignoring caller-supplied claims."""
    state = await unit.security()
    tenant = await state.get("tenant", "self")
    principal = await state.get("principal", ctx.principal)
    if tenant is None or tenant.unpack().get("enabled") is not True or principal is None:
        return None
    values = principal.unpack()
    revision = values.get("revision")
    if values.get("enabled") is not True or type(revision) is not int:
        return None
    ref = Ref("other_registered", ctx.principal, revision, ctx.tenant)
    record = await (await unit.repository(Principal)).get(ref)
    roles = set()
    for name in record.roles:
        role = await state.get("role", name)
        if role is not None and role.unpack().get("enabled") is True:
            roles.add(name)
    return replace(
        ctx,
        roles=frozenset(roles),
        attributes=record.attributes.unpack() | continuation_marker(ctx),
    )


async def active_address(state: SecurityState) -> str | None:
    """Read the current revision address inside the caller's transaction."""
    binding = await state.get("policy", "active")
    if binding is None:
        return None
    address = binding.unpack().get("epoch")
    if not isinstance(address, str):
        raise InvalidValue("Invalid active revision.")
    return address


@dataclass(frozen=True)
class Authority:
    address: str | None
    caller: RequestContext | None
    binding: str | None

    @property
    def stamp(self) -> tuple[str | None, str | None]:
        return self.address, self.binding


async def authority(unit: SecurityUnit, ctx: RequestContext) -> Authority:
    caller = await identity(unit, ctx)
    return Authority(
        await active_address(await unit.security()),
        caller,
        await identity_binding(unit, caller) if caller else None,
    )


@dataclass
class LoadedEngine:
    engine: PolicyEngine
    tenant_addresses: dict[str, str] = field(default_factory=dict)
    lock: anyio.Lock = field(default_factory=anyio.Lock)


@dataclass(frozen=True)
class CompiledRevision:
    policy: Bundle
    adapter: LoadedEngine


@dataclass(frozen=True)
class Evaluation:
    decision: PolicyDecision
    raw: PolicyDecision | None
    explanation: tuple[str, ...]
    failure_type: str | None = None


async def checkpoint(deadline: float) -> None:
    await anyio.lowlevel.checkpoint()
    task = asyncio.current_task()
    if task and task.cancelling():
        raise asyncio.CancelledError
    if anyio.current_time() >= deadline:
        raise TimeoutError


_ADMIN_DEADLINE = "The administrative deadline expired."


@contextmanager
def _operation_budget(seconds: float) -> Iterator[anyio.CancelScope]:
    with anyio.fail_after(seconds) as scope:
        yield scope
        if scope.cancel_called or anyio.current_time() >= scope.deadline:
            raise TimeoutError


class _PhaseTimes:
    """Accumulate each completed or interrupted interval on the event loop's clock."""

    def __init__(self, phase: str) -> None:
        self.phase = phase
        self.started = anyio.current_time()
        self.elapsed: dict[str, float] = {}
        self.storage = StorageTiming()

    def finish_interval(self) -> float:
        now = anyio.current_time()
        self.storage.enter(None)
        self.elapsed[self.phase] = self.elapsed.get(self.phase, 0.0) + (now - self.started)
        self.started = now
        return now

    def enter(self, phase: str) -> None:
        self.finish_interval()
        self.phase = phase
        if phase == "reader":
            self.storage.enter("reader_checkout")
        elif phase == "commit":
            self.storage.enter("commit_entry")


class _ChangePhases(_PhaseTimes):
    """Track the outer budget separately from time inside its authorization calls."""

    def __init__(self, deadline: float, phase: str) -> None:
        super().__init__(phase)
        self.deadline = deadline
        self.retries = 0
        self.expired = False
        self.authorization_elapsed: dict[str, float] | None = None

    def add_authorization(self, elapsed: dict[str, float]) -> None:
        if self.authorization_elapsed is None:
            self.authorization_elapsed = elapsed
        else:
            for phase, seconds in elapsed.items():
                self.authorization_elapsed[phase] = (
                    self.authorization_elapsed.get(phase, 0.0) + seconds
                )

    def enter(self, phase: str) -> None:
        if self.expired:
            return
        now = self.finish_interval()
        # A shielded database operation may return after the deadline. Keep its phase.
        self.expired = now >= self.deadline
        if not self.expired:
            self.phase = phase

    def start_commit(self) -> None:
        """At normal transaction exit, reject an expired budget before the commit begins."""
        self.enter("commit")
        if self.expired:
            raise TimeoutError
        self.storage.enter("commit_entry")

    def retry(self, phase: str) -> None:
        self.enter(phase)
        if not self.expired:
            self.retries += 1

    def failure(self, error: TimeoutError, request_id: str) -> JsonObject:
        self.enter(self.phase)
        attributes: dict[str, JsonValue] = {
            "request_id": request_id,
            "storage_elapsed_seconds": {**self.storage.elapsed},
            "phase": self.phase,
            "elapsed_seconds": {**self.elapsed},
            "retries": self.retries,
            "exception_type": type(error).__name__,
        }
        if self.authorization_elapsed is not None:
            attributes["authorization_elapsed_seconds"] = {**self.authorization_elapsed}
        return JsonObject(attributes)


async def _export_before(export: Callable[[], Awaitable[None]], deadline: float) -> bool:
    # Expose the existing budget to AnyIO exporters. A direct task timeout also
    # interrupts a suspended exporter inside its own shielded cancellation scope.
    async with asyncio.timeout_at(deadline):
        with anyio.CancelScope(deadline=deadline):
            await export()
            return True
    return False


async def bounded_export(export: Callable[[], Awaitable[None]], deadline: float) -> bool:
    """Run one exporter call before ``deadline``; report whether it finished.

    The call runs in its own task, so an exporter that raises, cancels itself or hangs
    cannot replace the caller's result. Cancellation of the caller is preserved.
    """
    try:
        # Isolate an exporter cancelling its own task from the service caller.
        return await asyncio.create_task(_export_before(export, deadline))
    except asyncio.CancelledError:
        # An export can await its own cancelled future. Preserve caller cancellation.
        task = asyncio.current_task()
        if task is None or task.cancelling():
            raise
    except Exception:
        pass
    return False


class _Lockout(Exception):
    """Roll back the savepoint before recording the staged evaluation in the outer writer."""

    def __init__(self, evaluation: Evaluation) -> None:
        self.evaluation = evaluation


class Enforcement:
    """Bind an evaluation to current authority at audit commit before releasing a decision."""

    def __init__(
        self,
        store: SecurityStore,
        clock: Clock,
        engine: Callable[[], PolicyEngine],
        *,
        timeout: float = 5,
        telemetry: Telemetry | None = None,
    ) -> None:
        if not isfinite(timeout) or timeout <= 0:
            raise ConfigurationError("Choose a positive policy deadline.")
        self.store = store
        self.clock = clock
        self.ids = IdGenerator(clock)
        self.engine = engine
        self._revisions: dict[str, CompiledRevision] = {}
        self._adapters: dict[int, LoadedEngine] = {}
        self.timeout = timeout
        self.telemetry = telemetry

    async def _report_failure(
        self,
        ctx: RequestContext | None,
        name: str,
        attributes: JsonObject,
        deadline: float | None,
        *,
        observed_at: datetime | None = None,
        value: float | None = None,
    ) -> None:
        """Use the remaining budget for export, with a local log even on deadline expiry."""
        try:
            point = TelemetryPoint(
                name=name, time=observed_at or self.clock.now(), attributes=attributes, value=value
            )
            telemetry = self.telemetry
            if (
                telemetry is not None
                and deadline is not None
                and await bounded_export(lambda: telemetry.log(ctx, point), deadline)
            ):
                return
            await _logging_telemetry().log(ctx, point)
        except Exception:
            # An exporter failure must never replace the public refusal.
            pass

    async def warn(
        self,
        ctx: RequestContext,
        name: str,
        attributes: JsonObject,
        *,
        deadline: float | None = None,
        observed_at: datetime | None = None,
        value: float | None = None,
    ) -> None:
        """Warn the operator, using the local log when a shared export budget runs out."""
        now = asyncio.get_running_loop().time()
        if deadline is None:
            deadline = now + self.timeout
        elif deadline <= now:
            # An expired absolute deadline can still start a fast exporter before cancellation.
            deadline = None
        await self._report_failure(
            ctx, name, attributes, deadline, observed_at=observed_at, value=value
        )

    async def record(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        decision: PolicyDecision,
        raw: PolicyDecision | None,
        explanation: tuple[str, ...],
        *,
        details: JsonObject | None = None,
        publish_notices: bool = True,
    ) -> None:
        """Stage one immutable decision, chained audit record and catalogued notices together."""
        await (await unit.repository(PolicyDecision)).append(decision, 0)
        chain = await unit.audit()
        _, previous = await chain.head()
        decision_ref = reference(decision)
        audit = PolicyAuditRecord(
            id="aud_" + decision.id.partition("_")[2],
            revision=1,
            tenant=ctx.tenant,
            created_at=self.clock.now(),
            created_by=ctx.principal,
            actor=ctx.principal,
            action=decision.action,
            resource=decision.resource,
            decision=decision_ref,
            outcome=decision.effect,
            previous_digest=previous,
            details=JsonObject(
                (details.unpack() if details is not None else {})
                | continuation_marker(ctx)
                | {
                    "policy_epoch": decision.policy_epoch,
                    "rules": list(decision.rules),
                    "explanation": list(explanation),
                    "obligations": list(decision.obligations),
                    "raw_effect": raw.effect if raw else None,
                    "raw_obligations": list(raw.obligations) if raw else [],
                    "decision_digest": decision.digest,
                }
            ),
        )
        await chain.append(audit)
        await (await unit.repository(PolicyAuditRecord)).append(audit, 0)
        if not publish_notices:
            return
        queue = await unit.outbox()
        notices = [("eaief.policy.decided.v1", decision_ref)]
        audit_ref = Ref("other_registered", audit.id, 1, ctx.tenant)
        if decision.effect == "deny":
            notices.append(("eaief.audit.denied.v1", audit_ref))
        for event_type, target in notices:
            await queue.append(
                Event(
                    id=self.ids.new("evt"),
                    revision=1,
                    tenant=ctx.tenant,
                    createdat=self.clock.now(),
                    createdby=ctx.principal,
                    source="urn:eaief:policy",
                    subject=target.id,
                    time=self.clock.now(),
                    type=event_type,
                    data=RevisionNotice(
                        kind="revision",
                        record=target,
                        evidence=(decision_ref,),
                        reason=decision.effect,
                    ),
                )
            )

    async def _prepare(
        self, caller: RequestContext, address: str, document: JsonObject
    ) -> CompiledRevision:
        # Installed, evaluated revisions live with this enforcement instance. The
        # active address is always fetched from storage, even for a cached revision.
        revision = self._revisions.get(address)
        if revision is None:
            policy = compiled_bundle(document)
            engine = self.engine()
            # A factory may return a preconfigured singleton. Its tenant binding
            # follows that instance across addresses, including after rollback.
            adapter = self._adapters.get(id(engine))
            if adapter is None:
                adapter = self._adapters[id(engine)] = LoadedEngine(engine)
            revision = self._revisions[address] = CompiledRevision(policy, adapter)
        adapter = revision.adapter
        if adapter.tenant_addresses.get(caller.tenant) != address:
            async with adapter.lock:
                if adapter.tenant_addresses.get(caller.tenant) != address:
                    await adapter.engine.load(caller, document)
                    adapter.tenant_addresses[caller.tenant] = address
        return revision

    async def _evaluate(
        self,
        ctx: RequestContext,
        request: PolicyRequest,
        snapshot: Authority,
        document: JsonObject | None,
        same_tenant: bool,
        supported: frozenset[str],
        deadline: float,
        identifier: str,
        submission: SubmissionRisk | None = None,
    ) -> Evaluation:
        caller = snapshot.caller
        address = snapshot.address or epoch(INACTIVE)
        raw = None
        failure_type = None
        explanation: tuple[str, ...] = ()
        if document is None:
            reason = "No active policy."
        elif caller is None or not same_tenant:
            reason = "Identity or resource unavailable."
        elif not valid_target(request.action, request.resource):
            reason = "Invalid administrative resource."
        else:
            try:
                # The writer must re-read authority, append the denial and commit even when
                # evaluation times out. Reserve two thirds of the remaining budget for it.
                with anyio.fail_after(max(0, (deadline - anyio.current_time()) / 3)) as evaluation:
                    revision = await self._prepare(caller, address, document)
                    engine = revision.adapter.engine
                    risk_permitted = True
                    if submission is not None:
                        attrs, risk_permitted = submission.evaluate(revision.policy.lattice)
                        request = PolicyRequest(
                            action=request.action, resource=request.resource, attributes=attrs
                        )
                    raw = await engine.decide(caller, request)
                    explanation = await engine.explain(caller, raw)
                    await anyio.lowlevel.checkpoint()
                if evaluation.cancel_called or anyio.current_time() >= evaluation.deadline:
                    raise TimeoutError
                if (raw.tenant, raw.principal, raw.action, raw.resource, raw.policy_epoch) != (
                    ctx.tenant,
                    ctx.principal,
                    request.action,
                    request.resource,
                    address,
                ):
                    reason = "Decision binding differs from the request."
                elif (
                    request.action == "egress" or request.action.startswith("egress.")
                ) and not revision.policy.destination_allows(request):
                    reason = "Destination classification is not permitted."
                elif not risk_permitted:
                    reason = "Unknown or insufficient classification or scope."
                elif submission is not None and not submission.supports(raw.obligations):
                    reason = "Unsupported submission obligations."
                elif (raw.effect == "permit_with_obligations") != bool(raw.obligations) or (
                    submission is None and not set(raw.obligations) <= supported
                ):
                    reason = "Unsupported or inconsistent obligations."
                else:
                    reason = ""
            except Exception as error:
                failure_type = type(error).__name__
                reason = "Policy engine unavailable."
        await checkpoint(deadline)
        decision = policy_decision(
            self.clock,
            self.ids,
            ctx,
            request,
            address,
            raw.effect if raw and not reason else "deny",
            raw.rules if raw else (),
            raw.obligations if raw and not reason else (),
            identifier,
        )
        return Evaluation(
            decision, raw, (*explanation, reason) if reason else explanation, failure_type
        )

    async def _evaluate_staged(
        self, unit: SecurityUnit, ctx: RequestContext, request: PolicyRequest, deadline: float
    ) -> Evaluation:
        """Evaluate an administrative operation against its own staged identity and policy."""
        snapshot = await authority(unit, ctx)
        document = (
            await (await unit.security()).bundle(snapshot.address) if snapshot.address else None
        )
        return await self._evaluate(
            ctx,
            request,
            snapshot,
            document,
            request.resource.tenant == ctx.tenant,
            frozenset(),
            deadline,
            self.ids.new("pol"),
        )

    async def verify_recovery_policy(
        self, unit: SecurityUnit, ctx: RequestContext, tenant: Ref, address: str, deadline: float
    ) -> None:
        """Require the staged recovery principal to be able to install and activate policy."""
        for action in ("admin.policy.install", "admin.policy.activate"):
            request = PolicyRequest(
                action=action, resource=tenant, attributes=JsonObject({"epoch": address})
            )
            checked = await self._evaluate_staged(unit, ctx, request, deadline)
            if checked.decision.effect != "permit":
                raise StorageConflict(
                    "The chosen recovery policy does not restore policy administration."
                )

    async def eligible(
        self, unit: SecurityUnit, ctx: RequestContext, action: str, target: Ref
    ) -> bool:
        """Recheck a prior voter's rights without authorising a new action for that person."""
        current = await authority(unit, ctx)
        if current.caller is None or current.address is None:
            return False
        bundle = await (await unit.security()).bundle(current.address)
        result = await self._evaluate(
            ctx,
            PolicyRequest(action=action, resource=target, attributes=JsonObject({})),
            current,
            bundle,
            ctx.tenant == target.tenant,
            frozenset(),
            anyio.current_time() + self.timeout,
            self.ids.new("pol"),
        )
        return result.decision.effect == "permit"

    async def enforce(
        self,
        ctx: RequestContext,
        action: str,
        resource: Ref,
        *,
        attributes: JsonObject | None = None,
        supported: frozenset[str] = frozenset(),
        bind_identity: bool = False,
        store_retrieval: RetrievalWrite | None = None,
        prepare_retrieval: Callable[[PolicyDecision], Awaitable[None]] | None = None,
        retrieval_deadline: float | None = None,
        _change: _ChangePhases | None = None,
        reserve_model: ModelReservationWrite | None = None,
        publish_governed: GovernedWrite | None = None,
        submission: SubmissionRisk | None = None,
        publish_context: Callable[[SecurityUnit, PolicyDecision], Awaitable[None]] | None = None,
    ) -> PolicyDecision:
        """Deliver only after a matching audit commit. Report reader startup loss as 503."""
        if submission is not None and action != "tool.submit":
            raise InvalidValue("Submission risk requires a tool submission decision.")
        if publish_governed is not None and action not in {
            "capability.register",
            "admin.approval.policy.install",
            "approval.request",
            "approval.request.read",
            "approval.decide",
            "approval.revoke",
            "plan.profile.install",
            "plan.propose",
            "plan.validate",
            "intent.admit",
            "tool.submit",
            "execution.journal",
            "execution.reconcile",
            "execution.cancel",
            "execution.compensate",
        }:
            raise InvalidValue("Governed publication requires its matching service action.")
        if (store_retrieval is not None and action != "retrieval.query") or (
            prepare_retrieval is not None and store_retrieval is None
        ):
            raise InvalidValue("Only retrieval.query can record a retrieval plan.")
        if publish_context is not None and (action != "egress.model" or reserve_model is not None):
            raise InvalidValue("Only model egress can publish a context projection.")
        if reserve_model is not None and action != "egress.model":
            raise InvalidValue("Only model egress can reserve a model observation.")
        identifier = self.ids.new("pol")
        preparations = 0
        times = _PhaseTimes("reader")
        deadline = times.started
        failure_type: str | None
        worker_unavailable = False
        try:
            same_tenant = resource.tenant == ctx.tenant
            local = (
                resource if same_tenant else Ref("operation", self.ids.new("opr"), 1, ctx.tenant)
            )
            request = PolicyRequest(
                action=action, resource=local, attributes=attributes or JsonObject({})
            )
            with ExitStack() as deadlines, times.storage.observe():
                budget = deadlines.enter_context(anyio.fail_after(self.timeout))
                deadline = budget.deadline
                await checkpoint(budget.deadline)
                while True:
                    times.enter("reader")
                    async with transaction(self.store, ctx, write=False) as reader:
                        snapshot = await authority(reader, ctx)
                        document = (
                            await (await reader.security()).bundle(snapshot.address)
                            if snapshot.address
                            else None
                        )
                    times.enter("evaluation")
                    result = await self._evaluate(
                        ctx,
                        request,
                        snapshot,
                        document,
                        same_tenant,
                        supported,
                        budget.deadline,
                        identifier,
                        **({"submission": submission} if submission is not None else {}),
                    )
                    if prepare_retrieval is not None and result.decision.effect != "deny":
                        await checkpoint(budget.deadline)
                        deadlines.close()
                        # External adapters run before the writer is acquired. The ordinary
                        # authority stamp below invalidates their input when policy changes.
                        times.enter("retrieval")
                        preparations += 1
                        try:
                            await prepare_retrieval(result.decision)
                        except SnapshotConflict:
                            if (
                                preparations >= MAX_RETRIEVAL_PREPARATIONS
                                or retrieval_deadline is None
                            ):
                                raise
                            remaining = retrieval_deadline - monotonic()
                            if remaining <= 0:
                                raise
                            # A fresh transaction uses the same budget as a later publication retry.
                            preparations += 1
                            with anyio.fail_after(remaining):
                                await prepare_retrieval(result.decision)
                        budget = deadlines.enter_context(anyio.fail_after(self.timeout))
                        deadline = budget.deadline
                    times.enter("writer")
                    async with transaction(self.store, ctx) as writer:
                        current = await authority(writer, ctx)
                        if current.stamp != snapshot.stamp:
                            # Never put a superseded evaluation in the decision chain.
                            if (
                                preparations < MAX_RETRIEVAL_PREPARATIONS
                                and anyio.current_time()
                                < budget.deadline - min(self.timeout / 10, 0.1)
                            ):
                                times.enter("commit")
                                continue
                            result = Evaluation(
                                policy_decision(
                                    self.clock,
                                    self.ids,
                                    ctx,
                                    request,
                                    current.address or epoch(INACTIVE),
                                    "deny",
                                    identifier=identifier,
                                ),
                                None,
                                (
                                    "Authority changed before commit and the retry budget expired."
                                    if preparations
                                    else "Authority changed before commit and the retry deadline expired.",
                                ),
                            )
                        state = await writer.security()
                        if current.address is None:
                            await state.save_bundle(INACTIVE)
                        decision = result.decision
                        if (
                            bind_identity
                            or action == "source.delete"
                            or action.startswith(("knowledge.", "hold."))
                            or action.startswith(
                                (
                                    "admin.",
                                    "budget.",
                                    "requirement.",
                                    "gate.",
                                    "gap.",
                                    "context.",
                                    "workflow.",
                                )
                            )
                        ) and decision.effect != "deny":
                            await state.put(
                                "identity-decision",
                                identifier,
                                JsonObject({"binding": current.binding}),
                            )
                        details = None
                        if store_retrieval is not None and decision.effect != "deny":
                            # Ranking has finished. Its fence and atomic publication share
                            # the ordinary writer budget, including record and commit.
                            details = await store_retrieval(writer, decision)
                            if details is None:
                                if preparations >= MAX_RETRIEVAL_PREPARATIONS:
                                    raise StorageConflict(
                                        "Retrieval observations did not stabilize."
                                    )
                                times.enter("commit")
                                continue
                        times.enter("record")
                        if store_retrieval is None:
                            if publish_governed is not None and (
                                decision.effect == "permit"
                                or (
                                    submission is not None
                                    and decision.effect == "permit_with_obligations"
                                )
                            ):
                                details = await publish_governed(writer, decision)
                            await self.record(
                                writer,
                                ctx,
                                decision,
                                result.raw,
                                result.explanation,
                                details=details,
                            )
                        else:
                            await self.record(
                                writer,
                                ctx,
                                decision,
                                result.raw,
                                result.explanation,
                                details=details,
                                publish_notices=False,
                            )
                        if publish_context is not None and decision.effect == "permit":
                            await publish_context(writer, decision)
                        if reserve_model is not None:
                            await reserve_model(writer, decision)
                        times.enter("commit")
                        await checkpoint(budget.deadline)
                    # A commit may finish after the caller has already cancelled.
                    await checkpoint(budget.deadline)
                    break
        except Exception as error:
            failure_type = type(error).__name__
            phase = times.phase
            # This reader failed before it could supply authority for the decision.
            worker_unavailable = phase == "reader" and isinstance(error, StorageWorkerUnavailable)
        else:
            if decision.effect != "deny":
                return decision
            failure_type = result.failure_type
            phase = "evaluation"
        finally:
            times.finish_interval()
            if _change is not None:
                _change.add_authorization(times.elapsed)
        if failure_type is not None:
            await self._report_failure(
                ctx,
                "eaief.policy.enforcement.failure",
                JsonObject(
                    {
                        "request_id": ctx.request_id,
                        "storage_elapsed_seconds": {**times.storage.elapsed},
                        "phase": phase,
                        "exception_type": failure_type,
                        "elapsed_seconds": {**times.elapsed},
                    }
                ),
                deadline,
            )
        if worker_unavailable:
            raise StorageWorkerUnavailable() from None
        raise PolicyDenied(decision=identifier) from None

    async def explain(self, ctx: RequestContext, target: Ref) -> tuple[str, ...]:
        """Read reasons for a stored decision only after an audited inspection permit."""
        await self.enforce(ctx, "policy.explain", target)
        with anyio.fail_after(self.timeout):
            async with transaction(self.store, ctx, write=False) as unit:
                decision = await (await unit.repository(PolicyDecision)).get(target)
                audit = await (await unit.repository(PolicyAuditRecord)).get(
                    Ref("other_registered", "aud_" + decision.id.partition("_")[2], 1, ctx.tenant)
                )
                notes = audit.details.unpack().get("explanation")
                if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
                    raise InvalidValue("Stored explanation unavailable.")
                return tuple(str(note) for note in notes)

    @asynccontextmanager
    async def operation_deadline(
        self, first_phase: str, *, request_id: str
    ) -> AsyncIterator[_ChangePhases]:
        """Report the reached phase and distinguish expiry inside the final commit."""
        try:
            with _operation_budget(self.timeout) as budget:
                phases = _ChangePhases(budget.deadline, first_phase)
                with phases.storage.observe():
                    yield phases
        except TimeoutError as error:
            name = "eaief.policy.change.timeout"
            attributes = phases.failure(error, request_id)
            problem = (
                CommitOutcomeUnknown("The outcome is unknown. Repeat the same request.")
                if phases.phase == "commit"
                else OperationTimeout(_ADMIN_DEADLINE)
            )
            problem.add_note(f"{name} {json.dumps(attributes.unpack(), sort_keys=True)}")
            await self._report_failure(None, name, attributes, budget.deadline)
            raise problem from None

    async def change(
        self,
        ctx: RequestContext,
        action: str,
        resource: Ref,
        arguments: JsonObject,
        operation: Operation,
        *,
        acknowledge_lockout: bool = False,
    ) -> JsonObject:
        """A governed change whose operation does not need the decision that admitted it."""

        async def undecided(unit: SecurityUnit, _: PolicyDecision) -> JsonObject:
            return await operation(unit)

        return await self.change_governed(
            ctx, action, resource, arguments, undecided, acknowledge_lockout=acknowledge_lockout
        )

    async def change_governed(
        self,
        ctx: RequestContext,
        action: str,
        resource: Ref,
        arguments: JsonObject,
        operation: GovernedWrite,
        *,
        acknowledge_lockout: bool = False,
    ) -> JsonObject:
        """Apply an idempotent administrative change while the authorising revision and identity still hold.

        The operation receives the stored decision that admitted it, for the records it writes.
        """
        if not action.startswith("admin."):
            raise InvalidValue("Choose a registered administrative action.")
        fingerprint = digest(
            {
                "action": action,
                "kind": resource.kind,
                "resource": resource.id,
                "revision": resource.revision,
                "arguments": arguments.unpack(),
                **({"acknowledge_lockout": True} if acknowledge_lockout is True else {}),
            }
        )
        async with self.operation_deadline("authorization", request_id=ctx.request_id) as phases:
            while True:
                phases.enter("authorization")
                decision = await self.enforce(
                    ctx, action, resource, attributes=arguments, _change=phases
                )
                phases.enter("writer")
                async with transaction(self.store, ctx) as unit:
                    state = await unit.security()
                    phases.enter("authority")
                    snapshot = await authority(unit, ctx)
                    if snapshot.address != decision.policy_epoch or snapshot.caller is None:
                        phases.retry("retry_authority")
                        continue
                    phases.enter("binding")
                    binding = await state.get("identity-decision", decision.id)
                    if binding is None or binding.unpack().get("binding") != snapshot.binding:
                        phases.retry("retry_binding")
                        continue
                    phases.enter("request_lookup")
                    request_key = digest({"actor": ctx.principal, "request": ctx.request_id})
                    old = await state.get("administrative-request", request_key)
                    if old is not None:
                        values = old.unpack()
                        if values.get("fingerprint") != fingerprint:
                            raise StorageConflict(
                                "The request identifier is bound to a different change."
                            )
                        result = values["result"]
                        if not isinstance(result, dict):
                            raise InvalidValue("Invalid administrative response.")
                        response = JsonObject(result)
                        phases.start_commit()
                        return response
                    request = PolicyRequest(action=action, resource=resource, attributes=arguments)
                    try:
                        phases.enter("savepoint")
                        async with unit.savepoint():
                            phases.enter("operation")
                            outcome = await operation(unit, decision)
                            # Administrative changes alone need to see their own uncommitted state.
                            phases.enter("staged_evaluation")
                            checked = await self._evaluate_staged(
                                unit, ctx, request, phases.deadline
                            )
                            phases.enter("savepoint_exit")
                            if (
                                checked.decision.effect == "deny"
                                and acknowledge_lockout is not True
                            ):
                                raise _Lockout(checked)
                    except _Lockout as refusal:
                        phases.enter("audit")
                        evaluation = refusal.evaluation
                        # Its policy may itself have been created in the rolled-back savepoint.
                        # Bind the refusal to the durable pre-change revision and name the staged one.
                        stored = policy_decision(
                            self.clock,
                            self.ids,
                            ctx,
                            request,
                            decision.policy_epoch,
                            "deny",
                            evaluation.decision.rules,
                            identifier=evaluation.decision.id,
                        )
                        await self.record(
                            unit,
                            ctx,
                            stored,
                            evaluation.raw,
                            (
                                *evaluation.explanation,
                                f"Post-change authority denied under {evaluation.decision.policy_epoch}.",
                            ),
                        )
                        phases.start_commit()
                        break
                    phases.enter("request_record")
                    await state.put(
                        "administrative-request",
                        request_key,
                        JsonObject(
                            {
                                "fingerprint": fingerprint,
                                "result": outcome.unpack(),
                                "decision": decision.id,
                            }
                        ),
                    )
                    details = outcome
                    if acknowledge_lockout is True:
                        details = JsonObject(
                            outcome.unpack()
                            | {
                                "acknowledge_lockout": True,
                                "post_change_epoch": checked.decision.policy_epoch,
                                "post_change_effect": checked.decision.effect,
                            }
                        )
                    phases.enter("audit")
                    await self.change_record(unit, ctx, decision, details)
                    phases.start_commit()
                    return outcome
        raise StorageConflict("The change would remove the caller's authority.")

    async def change_record(
        self, unit: SecurityUnit, ctx: RequestContext, decision: PolicyDecision, outcome: JsonObject
    ) -> None:
        """Bind the committed change and its nonsecret result to the separate authorisation event."""
        chain = await unit.audit()
        _, previous = await chain.head()
        await chain.append(
            PolicyAuditRecord(
                id=self.ids.new("aud"),
                revision=1,
                tenant=ctx.tenant,
                created_by=ctx.principal,
                created_at=self.clock.now(),
                actor=ctx.principal,
                action=decision.action + ".committed",
                resource=decision.resource,
                outcome="committed",
                decision=reference(decision),
                previous_digest=previous,
                details=JsonObject(outcome.unpack() | continuation_marker(ctx)),
            )
        )


async def identity_binding(unit: SecurityUnit, ctx: RequestContext) -> str:
    """Bind the persisted principal revision and currently enabled roles to an authorisation."""
    principal = await (await unit.security()).get("principal", ctx.principal)
    roles: list[JsonValue] = list(sorted(ctx.roles))
    return digest({"principal": principal.unpack() if principal else None, "roles": roles})


def valid_target(action: str, resource: Ref) -> bool:
    """Bind each privileged operation to the type and identity it will actually modify."""
    if action in ("admin.recover", "admin.bootstrap"):
        return False
    if action in {
        "admin.approval.policy.install",
        "admin.policy.activate",
        "admin.policy.install",
        "admin.role.set",
        "admin.tenant.status",
    }:
        return resource.kind == "other_registered" and resource.id == resource.tenant
    prefixes = {
        "admin.principal.create": "pri",
        "admin.principal.status": "pri",
        "admin.roles.assign": "pri",
        "admin.key.issue": "pri",
        "admin.key.revoke": "key",
        "admin.key.rotate": "key",
        "admin.key.status": "key",
    }
    prefix = prefixes.get(action)
    return prefix is None or (
        resource.kind == "other_registered" and resource.id.partition("_")[0] == prefix
    )
