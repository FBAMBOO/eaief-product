"""The single audited decision boundary for service calls."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from functools import cache
from math import isfinite
from typing import cast

import anyio
from pydantic import JsonValue

from eaief.kernel.canonical import digest
from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    OperationTimeout,
    PolicyDenied,
    StorageConflict,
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

Operation = Callable[[SecurityUnit], Awaitable[JsonObject]]
RetrievalWrite = Callable[[SecurityUnit, PolicyDecision], Awaitable[JsonObject]]


@cache
def _logging_telemetry() -> Telemetry:
    factory = discover_plugins("eaief.telemetry")["logging"].factory
    return cast(Telemetry, factory({}))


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
    return replace(ctx, roles=frozenset(roles), attributes=record.attributes.unpack())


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


@contextmanager
def operation_deadline(seconds: float) -> Iterator[anyio.CancelScope]:
    """Translate this operation's expiry and preserve external cancellation."""
    try:
        with anyio.fail_after(seconds) as scope:
            yield scope
            if scope.cancel_called or anyio.current_time() >= scope.deadline:
                raise TimeoutError
    except TimeoutError:
        raise OperationTimeout("The administrative deadline expired.") from None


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
        self, ctx: RequestContext, phase: str, failure_type: str, deadline: float
    ) -> None:
        """Use the remaining budget for export, with a local log even on deadline expiry."""
        try:
            point = TelemetryPoint(
                name="eaief.policy.enforcement.failure",
                time=self.clock.now(),
                attributes=JsonObject({"phase": phase, "exception_type": failure_type}),
            )
            if self.telemetry is not None:
                try:
                    with anyio.CancelScope(deadline=deadline):
                        await self.telemetry.log(ctx, point)
                        return
                except asyncio.CancelledError:
                    # An export can await its own cancelled future. Preserve caller cancellation.
                    task = asyncio.current_task()
                    if task is None or task.cancelling():
                        raise
                except Exception:
                    pass
            await _logging_telemetry().log(ctx, point)
        except Exception:
            # An exporter failure must never replace the public refusal.
            pass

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
                elif (raw.effect == "permit_with_obligations") != bool(raw.obligations) or not set(
                    raw.obligations
                ) <= supported:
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

    async def enforce(
        self,
        ctx: RequestContext,
        action: str,
        resource: Ref,
        *,
        attributes: JsonObject | None = None,
        supported: frozenset[str] = frozenset(),
        store_retrieval: RetrievalWrite | None = None,
        prepare_retrieval: Callable[[PolicyDecision], Awaitable[None]] | None = None,
    ) -> PolicyDecision:
        """Evaluate outside storage. Deliver only after a matching writer commits its audit."""
        if (store_retrieval is not None and action != "retrieval.query") or (
            prepare_retrieval is not None and store_retrieval is None
        ):
            raise InvalidValue("Only retrieval.query can record a retrieval plan.")
        identifier = self.ids.new("pol")
        phase = "reader"
        deadline = anyio.current_time()
        failure_type: str | None
        try:
            same_tenant = resource.tenant == ctx.tenant
            local = (
                resource if same_tenant else Ref("operation", self.ids.new("opr"), 1, ctx.tenant)
            )
            request = PolicyRequest(
                action=action, resource=local, attributes=attributes or JsonObject({})
            )
            with ExitStack() as deadlines:
                budget = deadlines.enter_context(anyio.fail_after(self.timeout))
                deadline = budget.deadline
                await checkpoint(budget.deadline)
                while True:
                    phase = "reader"
                    async with transaction(self.store, ctx, write=False) as reader:
                        snapshot = await authority(reader, ctx)
                        document = (
                            await (await reader.security()).bundle(snapshot.address)
                            if snapshot.address
                            else None
                        )
                    phase = "evaluation"
                    result = await self._evaluate(
                        ctx,
                        request,
                        snapshot,
                        document,
                        same_tenant,
                        supported,
                        budget.deadline,
                        identifier,
                    )
                    if prepare_retrieval is not None and result.decision.effect != "deny":
                        await checkpoint(budget.deadline)
                        deadlines.close()
                        # External adapters run before the writer is acquired. The ordinary
                        # authority stamp below invalidates their input when policy changes.
                        phase = "retrieval"
                        await prepare_retrieval(result.decision)
                        budget = deadlines.enter_context(anyio.fail_after(self.timeout))
                        deadline = budget.deadline
                    phase = "writer"
                    async with transaction(self.store, ctx) as writer:
                        current = await authority(writer, ctx)
                        if current.stamp != snapshot.stamp:
                            # Never put a superseded evaluation in the decision chain.
                            if anyio.current_time() < budget.deadline - min(self.timeout / 10, 0.1):
                                phase = "commit"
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
                                    "Authority changed before commit and the retry deadline expired.",
                                ),
                            )
                        state = await writer.security()
                        if current.address is None:
                            await state.save_bundle(INACTIVE)
                        decision = result.decision
                        if action.startswith("admin.") and decision.effect != "deny":
                            await state.put(
                                "identity-decision",
                                identifier,
                                JsonObject({"binding": current.binding}),
                            )
                        details = None
                        if store_retrieval is not None and decision.effect != "deny":
                            # The ordinary authorization is complete. Retrieval enforces its own
                            # declared deadline, including native cancellation and partial failure.
                            await checkpoint(budget.deadline)
                            deadlines.close()
                            phase = "retrieval"
                            details = await store_retrieval(writer, decision)
                            budget = deadlines.enter_context(anyio.fail_after(self.timeout))
                            deadline = budget.deadline
                        phase = "record"
                        if store_retrieval is None:
                            await self.record(writer, ctx, decision, result.raw, result.explanation)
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
                        phase = "commit"
                        await checkpoint(budget.deadline)
                    # A commit may finish after the caller has already cancelled.
                    await checkpoint(budget.deadline)
                    break
        except Exception as error:
            failure_type = type(error).__name__
        else:
            if decision.effect != "deny":
                return decision
            failure_type = result.failure_type
            phase = "evaluation"
        if failure_type is not None:
            await self._report_failure(ctx, phase, failure_type, deadline)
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
        """Apply an idempotent administrative change while the authorising revision and identity still hold."""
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
        with operation_deadline(self.timeout) as budget:
            while True:
                decision = await self.enforce(ctx, action, resource, attributes=arguments)
                async with transaction(self.store, ctx) as unit:
                    state = await unit.security()
                    snapshot = await authority(unit, ctx)
                    if snapshot.address != decision.policy_epoch or snapshot.caller is None:
                        continue
                    binding = await state.get("identity-decision", decision.id)
                    if binding is None or binding.unpack().get("binding") != snapshot.binding:
                        continue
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
                        return JsonObject(result)
                    request = PolicyRequest(action=action, resource=resource, attributes=arguments)
                    try:
                        async with unit.savepoint():
                            outcome = await operation(unit)
                            # Administrative changes alone need to see their own uncommitted state.
                            checked = await self._evaluate_staged(
                                unit, ctx, request, budget.deadline
                            )
                            if (
                                checked.decision.effect == "deny"
                                and acknowledge_lockout is not True
                            ):
                                raise _Lockout(checked)
                    except _Lockout as refusal:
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
                        break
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
                    await self.change_record(unit, ctx, decision, details)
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
                details=outcome,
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
