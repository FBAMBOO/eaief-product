"""Build immutable approval requests from admitted actions and authoritative policy decisions."""

import re
from dataclasses import asdict

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import ActionIntent, ApprovalRequest, JsonObject, PolicyDecision, RequestApproval
from eaief.model.state_machines import ApprovalState
from eaief.ports import SecurityUnit, transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.services.capabilities.requests import governed_write, permission, require_current
from eaief.services.planning.intents import action_digest
from eaief.services.planning.service import current_plan
from eaief.services.policy import Enforcement

from .policies import stored_policy


def approval_policy_address(decision: PolicyDecision) -> str:
    """Decode one exact policy address using the portable engine's obligation-name syntax."""
    if decision.effect == "permit_with_obligations" and len(decision.obligations) == 1:
        match = re.fullmatch(r"approval\.([0-9a-f]{64})", decision.obligations[0])
        if match:
            return "sha256:" + match[1]
    raise InvalidValue("The decision must require exactly one identified approval policy.")


class ApprovalRequests:
    """Request and read approvals through the current tenant's enforcement boundary."""

    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    async def request(self, ctx: RequestContext, command: RequestApproval, intent: Ref) -> Ref:
        """Create the pending request or replay its reference under present authority."""
        binding = command.binding
        tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
        permits = [
            await permission(self.policy, ctx, "intent.read", intent),
            await permission(self.policy, ctx, "plan.read", binding.plan),
            await permission(self.policy, ctx, "policy.decision.read", binding.policy_decision),
            await permission(self.policy, ctx, "approval.policy.read", tenant),
        ]
        pending: ApprovalRequest | None = None

        async def check(unit: SecurityUnit) -> None:
            nonlocal pending
            await require_current(unit, ctx, permits)
            if command.tenant != ctx.tenant or intent.tenant != ctx.tenant:
                raise MissingRecord("The approval inputs are unavailable.")
            stored = await (await unit.repository(ActionIntent)).get(intent)
            entry = await (await action_data(unit)).get("intent-key", stored.idempotency_key, 1)
            if entry is None or entry.target != intent:
                raise MissingRecord("The admitted action is unavailable.")
            if (
                binding.plan != stored.plan
                or binding.intent_digest != action_digest(stored)
                or binding.intent_digest != stored.action_digest
            ):
                raise InvalidValue("The approval binding does not match the admitted intent.")
            await current_plan(unit, stored.plan)
            decision = await (await unit.repository(PolicyDecision)).get(binding.policy_decision)
            if (
                decision.action != "tool.submit"
                or decision.resource != intent
                or decision.principal != ctx.principal
            ):
                raise InvalidValue("The submission decision does not belong to this request.")
            await require_current(unit, ctx, (decision,))
            address = approval_policy_address(decision)
            rules = await stored_policy(unit, address)
            now = self.policy.clock.now()
            pending = ApprovalRequest(
                id=self.policy.ids.new("arq"),
                tenant=ctx.tenant,
                revision=1,
                created_at=now,
                created_by=ctx.principal,
                binding=binding,
                requester=ctx.principal,
                approvers=rules.electorate(ctx.principal),
                quorum=rules.quorum,
                expires_at=rules.expiry(now),
                state=ApprovalState.PENDING,
                approval_policy_digest=address,
            )

        async def write(unit: SecurityUnit, decision: PolicyDecision) -> Ref:
            assert pending is not None
            await (await unit.repository(ApprovalRequest)).append(pending, 0)
            target = Ref("approval_request", pending.id, 1, ctx.tenant)
            data = await action_data(unit)
            previous = await data.latest("intent-approval", intent.id)
            sequence = previous.sequence + 1 if previous else 1
            await data.append(
                "intent-approval", intent.id, ActionLink(sequence, target, JsonObject({}))
            )
            await data.append(
                "approval-position",
                target.id,
                ActionLink(1, intent, JsonObject({"sequence": sequence})),
            )
            return target

        return await governed_write(
            self.policy,
            ctx,
            "approval.request",
            intent,
            command.idempotency_key,
            JsonObject({"command": command.model_dump(mode="json"), "intent": asdict(intent)}),
            check,
            write,
        )

    async def read(self, ctx: RequestContext, target: Ref) -> ApprovalRequest:
        """Resolve an immutable request revision under the reader's current access."""
        if target.tenant != ctx.tenant or target.kind != "approval_request":
            raise MissingRecord("The approval request is unavailable.")
        permit = await permission(self.policy, ctx, "approval.request.read", target)
        async with transaction(self.policy.store, ctx, write=False) as unit:
            await require_current(unit, ctx, (permit,))
            return await (await unit.repository(ApprovalRequest)).get(target)
