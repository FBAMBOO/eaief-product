"""Durable distinct votes, quorum transitions and revocation under the tenant writer."""

from dataclasses import asdict
from datetime import datetime

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    ActionIntent,
    Approval,
    ApprovalRequest,
    DecideApproval,
    Event,
    JsonObject,
    PolicyDecision,
    RevokeApproval,
)
from eaief.model.events import StateChange
from eaief.model.state_machines import ApprovalState, transition
from eaief.ports import SecurityUnit, transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.services.capabilities.requests import governed_write, permission, require_current
from eaief.services.policy import Enforcement

from .policies import stored_policy


def vote_slot(request: ApprovalRequest, principal: str) -> str:
    return digest({"request": request.id, "principal": principal})


async def request_head(unit: SecurityUnit, ref: Ref) -> ApprovalRequest:
    """Verify the supplied revision exists before resolving its logical request head."""
    repo = await unit.repository(ApprovalRequest)
    exact = await repo.get(ref)
    head = await (await action_data(unit)).latest("approval-request-head", exact.id)
    return await repo.get(head.target) if head else exact


async def approval_head(unit: SecurityUnit, ref: Ref) -> Approval:
    repo = await unit.repository(Approval)
    exact = await repo.get(ref)
    head = await (await action_data(unit)).latest("approval-head", exact.id)
    return await repo.get(head.target) if head else exact


async def change_request(
    unit: SecurityUnit,
    request: ApprovalRequest,
    state: ApprovalState,
    ctx: RequestContext,
    now: datetime,
    *,
    cause: JsonObject | None = None,
) -> ApprovalRequest:
    if request.state is None:
        raise InvalidValue("A historical request without governed state cannot change.")
    transition("approval", request.state, state)
    fields = request.model_dump(mode="json", exclude={"digest"})
    fields.update(
        state=state.value,
        revision=request.revision + 1,
        created_at=now.isoformat(),
        created_by=ctx.principal,
    )
    updated = ApprovalRequest.model_validate_json(canonical_json(fields))
    await (await unit.repository(ApprovalRequest)).append(updated, request.revision)
    await (await action_data(unit)).append(
        "approval-request-head",
        updated.id,
        ActionLink(
            updated.revision,
            Ref("approval_request", updated.id, updated.revision, ctx.tenant),
            cause or JsonObject({}),
        ),
    )

    return updated


async def require_unexpired(
    unit: SecurityUnit, ctx: RequestContext, request: ApprovalRequest, now: datetime
) -> None:
    """Publish time-driven closure before refusing a vote at or beyond the deadline."""
    if now >= request.expires_at:
        if request.state in (ApprovalState.PENDING, ApprovalState.APPROVED):
            await change_request(unit, request, ApprovalState.EXPIRED, ctx, now)
        raise InvalidValue("The approval request has expired.")


class ApprovalDecisions:
    """Accept one exact decision per authenticated eligible principal and request."""

    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    async def _save(
        self, unit: SecurityUnit, ctx: RequestContext, row: Approval, previous: ApprovalState
    ) -> Ref:
        transition("approval", previous, row.state)
        target = Ref("approval", row.id, row.revision, ctx.tenant)
        await (await unit.repository(Approval)).append(row, row.revision - 1)
        await (await action_data(unit)).append(
            "approval-head", row.id, ActionLink(row.revision, target, JsonObject({}))
        )
        await (await unit.outbox()).append(
            Event(
                id=self.policy.ids.new("evt"),
                tenant=ctx.tenant,
                revision=1,
                createdat=row.created_at,
                createdby=ctx.principal,
                time=row.created_at,
                source="urn:eaief:approvals",
                type=f"eaief.approval.{previous.value}_to_{row.state.value}.v1",
                subject=row.id,
                data=StateChange(
                    kind="transition",
                    previous=previous.value,
                    current=row.state.value,
                    reason=row.reason or row.state.value,
                ),
            )
        )
        return target

    async def current_request(self, ctx: RequestContext, ref: Ref) -> ApprovalRequest:
        """Read the latest stored state under present authority, including a recorded expiry."""
        if ref.tenant != ctx.tenant or ref.kind != "approval_request":
            raise MissingRecord("The approval request is unavailable.")
        result: ApprovalRequest | None = None

        async def observe(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
            nonlocal result
            try:
                result = await request_head(unit, ref)
            except MissingRecord:
                return JsonObject({"operation_outcome": "unavailable"})
            now = self.policy.clock.now()
            if (
                result.state in (ApprovalState.PENDING, ApprovalState.APPROVED)
                and now >= result.expires_at
            ):
                result = await change_request(unit, result, ApprovalState.EXPIRED, ctx, now)
            return JsonObject({"request_revision": result.revision, "state": result.state})

        try:
            await self.policy.enforce(ctx, "approval.request.read", ref, publish_governed=observe)
        except PolicyDenied:
            raise MissingRecord("The approval request is unavailable.") from None
        if result is None:
            raise MissingRecord("The approval request is unavailable.")
        return result

    async def read(self, ctx: RequestContext, ref: Ref) -> Approval:
        """Read the latest state of a vote under the caller's current authority."""
        if ref.tenant != ctx.tenant or ref.kind != "approval":
            raise MissingRecord("The approval is unavailable.")
        permit = await permission(self.policy, ctx, "approval.read", ref)
        async with transaction(self.policy.store, ctx, write=False) as reader:
            await require_current(reader, ctx, (permit,))
            return await approval_head(reader, ref)

    async def decide(self, ctx: RequestContext, command: DecideApproval) -> Ref:
        permit = await permission(self.policy, ctx, "approval.request.read", command.request)
        request: ApprovalRequest
        previous: Ref | None = None
        cause: JsonObject | None = None

        async def check(unit: SecurityUnit) -> None:
            nonlocal request, previous
            await require_current(unit, ctx, (permit,))
            if command.tenant != ctx.tenant:
                raise MissingRecord("The approval request is unavailable.")
            request = await request_head(unit, command.request)
            await require_unexpired(unit, ctx, request, self.policy.clock.now())
            if ctx.principal == request.requester or ctx.principal not in request.approvers:
                raise InvalidValue("The caller is not eligible to decide this request.")
            if command.binding_digest != digest(request.binding.model_dump(mode="json")):
                raise InvalidValue("The decision does not match the requested binding.")
            if request.state in (
                ApprovalState.CONSUMED,
                ApprovalState.REVOKED,
                ApprovalState.EXPIRED,
            ):
                raise InvalidValue("The request is closed to new decisions.")
            prior = await (await action_data(unit)).get(
                "approval-vote", vote_slot(request, ctx.principal), 1
            )
            if prior is not None:
                vote = await (await unit.repository(Approval)).get(prior.target)
                if vote.state.value != command.decision:
                    raise StorageConflict("The approver already made a different decision.")
                previous = prior.target
            elif request.state not in (ApprovalState.PENDING, ApprovalState.APPROVED):
                raise InvalidValue("The request is closed to new decisions.")

        async def write(unit: SecurityUnit, decision: PolicyDecision) -> Ref:
            nonlocal cause
            if previous is not None:
                return previous
            if request.approval_policy_digest is None:
                raise InvalidValue("The request lacks a bound approval policy.")
            rules = await stored_policy(unit, request.approval_policy_digest)
            now = self.policy.clock.now()
            await require_unexpired(unit, ctx, request, now)
            row = Approval(
                id=self.policy.ids.new("apr"),
                tenant=ctx.tenant,
                revision=1,
                created_by=ctx.principal,
                created_at=now,
                approver=ctx.principal,
                request=Ref("approval_request", request.id, 1, ctx.tenant),
                binding=request.binding,
                state=ApprovalState(command.decision),
                reason=command.reason,
            )
            target = await self._save(unit, ctx, row, ApprovalState.PENDING)
            data = await action_data(unit)
            await data.append(
                "approval-vote",
                vote_slot(request, ctx.principal),
                ActionLink(1, target, JsonObject({})),
            )
            # Each tally update shares the unique vote's transaction, including its outbox event.
            tally = await data.latest("approval-tally", request.id)
            total = tally.sequence + 1 if tally else 1
            before = tally.document.unpack()["approved"] if tally else 0
            if type(before) is not int:
                raise StorageIntegrity("The approval tally is invalid.")
            approved = before + int(row.state == ApprovalState.APPROVED)
            await data.append(
                "approval-tally",
                request.id,
                ActionLink(total, target, JsonObject({"approved": approved})),
            )
            if request.state == ApprovalState.APPROVED:
                if row.state == ApprovalState.REJECTED and rules.rejection_ends_request:
                    cause = JsonObject(
                        {
                            "vote": asdict(target),
                            "approval_policy_digest": request.approval_policy_digest,
                        }
                    )
                    await change_request(
                        unit, request, ApprovalState.REVOKED, ctx, now, cause=cause
                    )
                return target
            if approved >= request.quorum:
                await change_request(unit, request, ApprovalState.APPROVED, ctx, row.created_at)
            elif (
                row.state == ApprovalState.REJECTED and rules.rejection_ends_request
            ) or approved + len(request.approvers) - total < request.quorum:
                await change_request(unit, request, ApprovalState.REJECTED, ctx, row.created_at)
            return target

        return await governed_write(
            self.policy,
            ctx,
            "approval.decide",
            command.request,
            command.idempotency_key,
            JsonObject(command.model_dump(mode="json")),
            check,
            write,
            audit_cause=lambda: cause,
        )

    async def consume(
        self,
        unit: SecurityUnit,
        ctx: RequestContext,
        target: Ref,
        intent: ActionIntent,
        decision: PolicyDecision,
        *,
        cutoff: int = 0,
    ) -> tuple[Ref, ...]:
        """Consume the open request and all affirmative votes in the broker's submission writer."""
        request = await request_head(unit, target)
        await require_unexpired(unit, ctx, request, self.policy.clock.now())
        if request.state != ApprovalState.APPROVED or request.requester != ctx.principal:
            raise InvalidValue("The approval request cannot authorize submission.")
        from .requests import approval_policy_address

        address = approval_policy_address(decision)
        if (
            request.binding.intent_digest != intent.action_digest
            or request.binding.plan != intent.plan
            or request.approval_policy_digest != address
        ):
            raise InvalidValue("The approving set belongs to another binding.")
        rules = await stored_policy(unit, address)
        if rules.reapprove_on_resume and cutoff:
            position = await (await action_data(unit)).get("approval-position", request.id, 1)
            sequence = position.document.unpack().get("sequence") if position else None
            if type(sequence) is not int or sequence <= cutoff:
                raise InvalidValue("Resumption requires a fresh approval request.")
        bound = await (await unit.repository(PolicyDecision)).get(request.binding.policy_decision)
        if (
            bound.principal,
            bound.resource,
            bound.action,
            bound.effect,
            bound.rules,
            bound.obligations,
        ) != (
            decision.principal,
            decision.resource,
            decision.action,
            decision.effect,
            decision.rules,
            decision.obligations,
        ):
            raise InvalidValue("The submission decision has changed.")
        data = await action_data(unit)
        approving: list[Approval] = []
        for person in request.approvers:
            slot = await data.get("approval-vote", vote_slot(request, person), 1)
            if slot is None:
                continue
            vote = await approval_head(unit, slot.target)
            if (
                vote.request.id != request.id
                or vote.approver != person
                or vote.binding != request.binding
                or vote.state not in (ApprovalState.APPROVED, ApprovalState.REJECTED)
            ):
                raise InvalidValue("A vote is no longer valid for this submission.")
            if vote.state == ApprovalState.APPROVED:
                approving.append(vote)
        if len(approving) < request.quorum:
            raise InvalidValue("The approving set does not meet quorum.")
        now = self.policy.clock.now()
        await require_unexpired(unit, ctx, request, now)
        consumed = []
        async with unit.savepoint():
            for vote in approving:
                fields = vote.model_dump(mode="json", exclude={"digest"})
                fields.update(
                    state=ApprovalState.CONSUMED,
                    revision=vote.revision + 1,
                    created_at=now.isoformat(),
                    created_by=ctx.principal,
                )
                row = Approval.model_validate_json(canonical_json(fields))
                consumed.append(await self._save(unit, ctx, row, ApprovalState.APPROVED))
            await change_request(unit, request, ApprovalState.CONSUMED, ctx, now)
        return tuple(consumed)

    async def revoke(self, ctx: RequestContext, command: RevokeApproval) -> Ref:
        permit = await permission(self.policy, ctx, "approval.read", command.approval)
        vote: Approval

        async def check(unit: SecurityUnit) -> None:
            nonlocal vote
            await require_current(unit, ctx, (permit,))
            if command.tenant != ctx.tenant:
                raise MissingRecord("The approval is unavailable.")
            vote = await approval_head(unit, command.approval)
            if vote.state not in (
                ApprovalState.APPROVED,
                ApprovalState.REVOKED,
                ApprovalState.CONSUMED,
            ):
                raise InvalidValue("Only an affirmative approval can be revoked.")

        async def write(unit: SecurityUnit, decision: PolicyDecision) -> Ref:
            if vote.state == ApprovalState.CONSUMED:
                target = Ref("approval", vote.id, vote.revision, ctx.tenant)
                data = await action_data(unit)
                latest = await data.latest("late-approval-revocation", vote.id)
                note = JsonObject(
                    {
                        "reason": command.reason,
                        "actor": ctx.principal,
                        "request": ctx.request_id,
                        "at": self.policy.clock.now().isoformat(),
                    }
                )
                await data.append(
                    "late-approval-revocation",
                    vote.id,
                    ActionLink(latest.sequence + 1 if latest else 1, target, note),
                )
                return target
            if vote.state == ApprovalState.REVOKED:
                return Ref("approval", vote.id, vote.revision, ctx.tenant)
            now = self.policy.clock.now()
            fields = vote.model_dump(mode="json", exclude={"digest"})
            fields.update(
                state="revoked",
                revision=vote.revision + 1,
                created_at=now.isoformat(),
                created_by=ctx.principal,
                reason=command.reason,
            )
            updated = Approval.model_validate_json(canonical_json(fields))
            target = await self._save(unit, ctx, updated, vote.state)
            request = await request_head(unit, vote.request)
            if request.state in (ApprovalState.PENDING, ApprovalState.APPROVED):
                await change_request(unit, request, ApprovalState.REVOKED, ctx, now)
            return target

        return await governed_write(
            self.policy,
            ctx,
            "approval.revoke",
            command.approval,
            command.idempotency_key,
            JsonObject(command.model_dump(mode="json")),
            check,
            write,
        )
