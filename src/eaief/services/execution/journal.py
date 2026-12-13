"""Append execution transitions, recoverable heads and their audited journal points."""

from datetime import datetime
from enum import StrEnum

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import (
    ActionIntent,
    Event,
    Execution,
    IdempotencyEntry,
    JsonObject,
    Lease,
    PolicyDecision,
)
from eaief.model.events import StateChange
from eaief.model.state_machines import ExecutionState, transition
from eaief.ports import SecurityUnit
from eaief.ports.action_storage import ActionLink, action_data
from eaief.ports.storage import require_lease
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import continuation_marker


class Point(StrEnum):
    QUEUED = "queued"
    LEASE_ACQUIRED = "lease_acquired"
    PRE_SUBMIT_STOPPED = "pre_submit_stopped"
    SUBMIT_AUTHORIZED = "submit_authorized"
    SUBMIT_OBSERVED = "submit_observed"
    RECONCILE_STARTED = "reconcile_started"
    STATUS_AUTHORIZED = "status_authorized"
    STATUS_OBSERVED = "status_observed"
    READBACK_AUTHORIZED = "readback_authorized"
    READBACK_OBSERVED = "readback_observed"
    REPLAY_AUTHORIZED = "replay_authorized"
    REPLAY_OBSERVED = "replay_observed"
    CANCEL_AUTHORIZED = "cancel_authorized"
    CANCEL_OBSERVED = "cancel_observed"
    COMPENSATION_LINKED = "compensation_linked"
    COMPENSATE_AUTHORIZED = "compensate_authorized"
    COMPENSATE_OBSERVED = "compensate_observed"
    SETTLED = "settled"


def execution_ref(row: Execution) -> Ref:
    return Ref("execution", row.id, row.revision, row.tenant)


def claim_key(intent: ActionIntent, domain: str) -> str:
    return digest(
        {
            "tenant": intent.tenant,
            "domain": domain,
            "kind": intent.target.kind,
            "target": intent.target.id,
        }
    )


async def bind_operation(
    unit: SecurityUnit,
    ctx: RequestContext,
    operation: str,
    target: Ref,
    arguments: JsonObject,
    command_key: str | None = None,
) -> bool:
    """Bind the request and optional command key to one authenticated operation."""
    bindings = await unit.idempotency(operation)
    fingerprint = digest(
        {
            "actor": ctx.principal,
            "purpose": ctx.purpose,
            "mode": ctx.control_mode.value,
            "target": target.id,
            "arguments": arguments.unpack(),
        }
    )
    keys = [digest({"request": ctx.request_id})]
    if command_key is not None:
        keys.append(digest({"command": command_key}))
    prior = [await bindings.lookup(key) for key in keys]
    if any(entry is not None and entry.fingerprint != fingerprint for entry in prior):
        raise StorageConflict("The request identifier is bound to a different execution operation.")
    for key, entry in zip(keys, prior, strict=True):
        if entry is None:
            await bindings.bind(IdempotencyEntry(key=key, fingerprint=fingerprint, result=target))
    return all(entry is None for entry in prior)


async def current_execution(unit: SecurityUnit, target: Ref) -> Execution:
    repo = await unit.repository(Execution)
    await repo.get(target)
    latest = await (await action_data(unit)).latest("execution-journal", target.id)
    if latest is None:
        raise StorageIntegrity("An execution lacks its journal.")
    return await repo.get(latest.target)


async def acquire(
    unit: SecurityUnit, policy: Enforcement, ctx: RequestContext, key: str, holder: str, ttl: int
) -> Lease:
    data = await action_data(unit)
    slot = await data.get("execution-fence-domain", key, 1)
    if slot is None:
        target = Ref("other_registered", policy.ids.new("tgt"), 1, ctx.tenant)
        await data.append("execution-fence-domain", key, ActionLink(1, target, JsonObject({})))
    else:
        target = slot.target
    return await (await unit.leases()).acquire(target, holder, ttl)


async def queue_fence(
    unit: SecurityUnit, policy: Enforcement, ctx: RequestContext, key: str, ttl: int
) -> int:
    """A queued record has no owner. Its initial fence can never authorize a call."""
    data = await action_data(unit)
    seed = await data.get("execution-admission-fence", key, 1)
    if seed is not None:
        value = seed.document.unpack().get("fence")
        if type(value) is not int or value < 1:
            raise StorageIntegrity("Invalid initial target fence.")
        return value
    lease = await acquire(unit, policy, ctx, key, policy.ids.new("own"), ttl)
    await data.append(
        "execution-admission-fence",
        key,
        ActionLink(1, lease.resource, JsonObject({"fence": lease.fence})),
    )
    await (await unit.leases()).release(lease)
    return lease.fence


def _compensation_claim(row: Execution) -> str | None:
    """Keep the original reserved unless this attempt definitively had no effect."""
    if row.compensates is None or row.state in (
        ExecutionState.FAILED_PRE_SUBMIT,
        ExecutionState.CANCELLED_BEFORE_SUBMIT,
    ):
        return None
    if row.state == ExecutionState.EFFECT_MISMATCH and row.reason in (
        "target_refused",
        "no_effect_observed",
    ):
        return None
    return row.compensates.id


async def append_point(
    policy: Enforcement,
    unit: SecurityUnit,
    ctx: RequestContext,
    decision: PolicyDecision,
    point: Point,
    row: Execution,
    *,
    previous: Execution | None,
    detail: JsonObject,
) -> None:
    data = await action_data(unit)
    if previous is not None and previous.state != row.state:
        transition("execution", previous.state, row.state)
        await (await unit.outbox()).append(
            Event(
                id=policy.ids.new("evt"),
                revision=1,
                tenant=ctx.tenant,
                source="urn:eaief:execution",
                subject=row.id,
                time=row.created_at,
                createdat=row.created_at,
                createdby=ctx.principal,
                type=f"eaief.execution.{previous.state.value}_to_{row.state.value}.v1",
                data=StateChange(
                    kind="transition",
                    previous=previous.state.value,
                    current=row.state.value,
                    reason=row.reason or point.value,
                ),
            )
        )
    await (await unit.repository(Execution)).append(row, row.revision - 1)
    record = JsonObject(
        {
            **continuation_marker(ctx),
            "point": point.value,
            "fence": row.fence,
            "detail": detail.unpack(),
            "decision": decision.id,
            "at": row.created_at.isoformat(),
        }
    )
    await data.append(
        "execution-journal", row.id, ActionLink(row.revision, execution_ref(row), record)
    )
    occurrence = await data.latest("execution-point-" + point.value, row.id)
    await data.append(
        "execution-point-" + point.value,
        row.id,
        ActionLink(
            1 if occurrence is None else occurrence.sequence + 1, execution_ref(row), detail
        ),
    )
    await data.track(
        row.id,
        row.state.value,
        row.lease_expires_at or row.created_at,
        _compensation_claim(row),
    )
    await policy.change_record(unit, ctx, decision, record)


def advance(
    row: Execution, ctx: RequestContext, now: datetime, state: ExecutionState, **changes: JsonValue
) -> Execution:
    document: dict[str, JsonValue] = row.model_dump(mode="json", exclude={"digest"})
    document.update(
        state=state.value,
        created_at=now.isoformat(),
        created_by=ctx.principal,
        revision=row.revision + 1,
        **changes,
    )
    return Execution.model_validate_json(canonical_json(document))


async def require_fence(unit: SecurityUnit, row: Execution, lease: Lease, now: datetime) -> None:
    if row.owner != lease.holder or row.fence != lease.fence or now >= lease.expires_at:
        raise StorageConflict("The execution fence is stale.")
    await require_lease(unit, lease)
