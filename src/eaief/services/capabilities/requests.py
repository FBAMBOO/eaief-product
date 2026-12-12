"""Commit an authorised action, its request bindings, refusal evidence and notices together."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    InvalidPlugin,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    Event,
    IdempotencyEntry,
    JsonObject,
    PolicyDecision,
    RevisionNotice,
    Validation,
)
from eaief.model.policy import reference
from eaief.ports import SecurityUnit
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import authority

Refusal = InvalidValue | InvalidPlugin | MissingRecord | StorageConflict
REFUSALS = (InvalidValue, InvalidPlugin, MissingRecord, StorageConflict)
Check = Callable[[SecurityUnit], Awaitable[None]]
Write = Callable[[SecurityUnit, PolicyDecision], Awaitable[Ref]]
Failed = Callable[[SecurityUnit, Ref], Awaitable[None]]
Deliver = Callable[[SecurityUnit, Ref], Awaitable[Ref]]


async def permission(
    policy: Enforcement,
    ctx: RequestContext,
    action: str,
    target: Ref,
    attributes: JsonObject | None = None,
) -> PolicyDecision | None:
    """Obtain an identity-bound permit for a related record, returning None on policy denial."""
    try:
        return await policy.enforce(ctx, action, target, attributes=attributes, bind_identity=True)
    except PolicyDenied:
        return None


async def require_current(
    unit: SecurityUnit, ctx: RequestContext, permits: Sequence[PolicyDecision | None]
) -> None:
    """Refuse to use a related permit after its identity or policy revision has changed."""
    current = await authority(unit, ctx)
    state = await unit.security()
    for permit in permits:
        if permit is None or current.caller is None or permit.policy_epoch != current.address:
            raise MissingRecord("A required resource is unavailable.")
        entry = await state.get("identity-decision", permit.id)
        if entry is None or entry.unpack().get("binding") != current.binding:
            raise MissingRecord("A required resource is unavailable.")


async def verdict(
    policy: Enforcement,
    unit: SecurityUnit,
    ctx: RequestContext,
    target: Ref,
    error: Refusal | None = None,
) -> Ref:
    """Append the immutable result of an operation check within the caller transaction."""
    row = Validation(
        id=policy.ids.new("val"),
        tenant=ctx.tenant,
        revision=1,
        created_by=ctx.principal,
        created_at=policy.clock.now(),
        target=target,
        outcome="failed" if error else "passed",
        evidence=(),
        detail=f"{error.code} {error}" if error else "The plan passed the profile.",
    )
    await (await unit.repository(Validation)).append(row, 0)
    return Ref("validation", row.id, row.revision, row.tenant)


async def plan_notice(
    policy: Enforcement,
    unit: SecurityUnit,
    ctx: RequestContext,
    event_type: str,
    plan: Ref,
    decision: PolicyDecision,
    *evidence: Ref,
    source: str = "urn:eaief:planning",
) -> None:
    """Enqueue the published plan revision notice with the exact decision and evidence."""
    now = policy.clock.now()
    await (await unit.outbox()).append(
        Event(
            id=policy.ids.new("evt"),
            tenant=ctx.tenant,
            revision=1,
            createdat=now,
            createdby=ctx.principal,
            time=now,
            source=source,
            type=event_type,
            subject=plan.id,
            data=RevisionNotice(
                kind="revision",
                record=plan,
                evidence=(reference(decision), *evidence),
                reason=decision.action,
            ),
        )
    )


async def governed_write(
    policy: Enforcement,
    ctx: RequestContext,
    action: str,
    target: Ref,
    key: str,
    arguments: JsonObject,
    check: Check,
    write: Write,
    *,
    failed: Failed | None = None,
    deliver: Deliver | None = None,
    audit_cause: Callable[[], JsonObject | None] | None = None,
) -> Ref:
    """Recheck present access even for replay. Persist domain refusals before raising them."""
    fingerprint = digest(
        {
            "actor": ctx.principal,
            "purpose": ctx.purpose,
            "mode": ctx.control_mode.value,
            "action": action,
            "target": asdict(target),
            "arguments": arguments.unpack(),
        }
    )
    response: Ref | None = None
    refusal: Refusal | None = None

    async def publish(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
        nonlocal response, refusal
        bindings = await unit.idempotency(action)
        keys = (digest({"request": ctx.request_id}), digest({"command_key": key}))
        entries = [await bindings.lookup(k) for k in keys]
        if any(entry is not None and entry.fingerprint != fingerprint for entry in entries):
            refusal = StorageConflict("The request identifier is bound to a different operation.")
            return JsonObject({"operation_outcome": "refused", "reason": str(refusal)})
        prior = next((entry.result for entry in entries if entry is not None), None)
        try:
            await check(unit)
            if prior is None:
                response = await write(unit, decision)
            else:
                response = prior
        except REFUSALS as error:
            refusal = error
            if prior is None:
                response = await verdict(policy, unit, ctx, target, error)
                if failed is not None:
                    await failed(unit, response)
            else:
                response = prior
        assert response is not None
        for k, entry in zip(keys, entries, strict=True):
            if entry is None:
                await bindings.bind(
                    IdempotencyEntry(key=k, fingerprint=fingerprint, result=response)
                )
        if refusal is None and response.kind == "validation":
            record = await (await unit.repository(Validation)).get(response)
            if record.outcome == "failed":
                code, _, message = record.detail.partition(" ")
                error_type = next((typ for typ in REFUSALS if typ.code == code), InvalidValue)
                refusal = error_type(message)
        if refusal is None and deliver is not None:
            try:
                response = await deliver(unit, response)
            except REFUSALS as error:
                refusal = error
        cause = audit_cause() if audit_cause is not None else None
        return JsonObject(
            {
                **({"cause": cause.unpack()} if cause is not None else {}),
                "operation_outcome": "refused" if refusal else "accepted",
                "reason": str(refusal) if refusal else None,
                "result": asdict(response),
                "replayed": prior is not None,
            }
        )

    await policy.enforce(ctx, action, target, publish_governed=publish)
    if refusal is not None:
        raise refusal
    if response is None:
        raise PolicyDenied()
    return response
