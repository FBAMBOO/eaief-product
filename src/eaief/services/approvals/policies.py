"""Install and resolve the exact tenant-local approval policy named by a decision."""

from datetime import datetime, timedelta
from typing import Literal, Self

from pydantic import model_validator

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageIntegrity
from eaief.kernel.ids import parse_id
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PolicyDecision
from eaief.model.base import Positive, Value
from eaief.ports import SecurityUnit, transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.services.capabilities.requests import governed_write, permission, require_current
from eaief.services.policy import Enforcement


class ApprovalPolicy(Value):
    """Immutable, closed policy syntax. All controls must be supplied explicitly."""

    eligible_principals: tuple[str, ...]
    quorum: Positive
    separation_of_duties: Literal["exclude_requester"]
    lifetime_seconds: Positive
    rejection_ends_request: bool
    reapprove_on_resume: bool

    @model_validator(mode="after")
    def _eligible(self) -> Self:
        for principal in self.eligible_principals:
            parse_id(principal, expected_prefix="pri")
        if len(set(self.eligible_principals)) != len(self.eligible_principals):
            raise InvalidValue("Eligible principals must be distinct.")
        if len(self.eligible_principals) < self.quorum:
            raise InvalidValue("The approval quorum exceeds the eligible population.")
        return self

    def electorate(self, requester: str) -> tuple[str, ...]:
        """Apply separation of duties before materialising the eligible set."""
        eligible = tuple(person for person in self.eligible_principals if person != requester)
        if len(eligible) < self.quorum:
            raise InvalidValue("The quorum is unreachable after excluding the requester.")
        return eligible

    def expiry(self, now: datetime) -> datetime:
        """Refuse lifetimes outside the clock's representable range."""
        try:
            return now + timedelta(seconds=self.lifetime_seconds)
        except OverflowError:
            raise InvalidValue("The approval lifetime exceeds the supported clock range.") from None


async def stored_policy(unit: SecurityUnit, address: str) -> ApprovalPolicy:
    """Read a content-addressed policy under an already authorised transaction."""
    existing = await (await action_data(unit)).get("approval-policy", address, 1)
    if existing is None:
        raise MissingRecord("The approval policy is unavailable.")
    document = existing.document.unpack()
    if digest(document) != address:
        raise StorageIntegrity("The approval policy failed its digest check.")
    return ApprovalPolicy.model_validate_json(canonical_json(document))


class ApprovalPolicies:
    """Govern installation and access; the canonical document digest identifies the version."""

    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    async def install(self, ctx: RequestContext, document: JsonObject) -> str:
        """Install one immutable version and return its digest, including on a legitimate replay."""
        tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
        address = digest(document.unpack())

        async def check(unit: SecurityUnit) -> None:
            rules = ApprovalPolicy.model_validate_json(canonical_json(document.unpack()))
            rules.expiry(self.policy.clock.now())

        async def write(unit: SecurityUnit, decision: PolicyDecision) -> Ref:
            data = await action_data(unit)
            existing = await data.get("approval-policy", address, 1)
            if existing is not None:
                await stored_policy(unit, address)
                return existing.target
            target = Ref("other_registered", self.policy.ids.new("apv"), 1, ctx.tenant)
            await data.append("approval-policy", address, ActionLink(1, target, document))
            return target

        await governed_write(
            self.policy,
            ctx,
            "admin.approval.policy.install",
            tenant,
            ctx.request_id,
            document,
            check,
            write,
        )
        return address

    async def resolve(self, ctx: RequestContext, address: str) -> ApprovalPolicy:
        """Return the exact version only under the reader's current tenant permission."""
        tenant = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
        permit = await permission(self.policy, ctx, "approval.policy.read", tenant)
        async with transaction(self.policy.store, ctx, write=False) as unit:
            await require_current(unit, ctx, (permit,))
            return await stored_policy(unit, address)
