"""Knowledge command admission, replay receipts and immutable envelopes."""

from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import TypedDict

from pydantic import JsonValue

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import Command, JsonObject, PolicyDecision, Revision, SubmitFeedback
from eaief.ports import SecurityUnit
from eaief.services.policy import Enforcement
from eaief.services.requirements.store import Writes


def category(command: SubmitFeedback) -> str:
    """Old wire records remain decodable. New intake needs an explicit category."""
    if command.category is None:
        raise InvalidValue("Feedback needs a category.")
    return command.category


def ref(row: Revision) -> Ref:
    kind = {
        "knw": "knowledge",
        "evd": "evidence",
        "obj": "information",
        "pol": "policy_decision",
        "src": "source",
        "fbk": "feedback",
    }.get(row.prefix, "other_registered")
    return Ref(kind, row.id, row.revision, row.tenant)


class Envelope(TypedDict):
    id: str
    tenant: str
    revision: int
    created_at: datetime
    created_by: str


@dataclass(frozen=True)
class Writer:
    policy: Enforcement
    ctx: RequestContext
    unit: SecurityUnit
    decision: PolicyDecision
    now: datetime

    def envelope(self, prefix: str, previous: Revision | None = None) -> Envelope:
        return Envelope(
            id=previous.id if previous else self.policy.ids.new(prefix),
            tenant=self.ctx.tenant,
            revision=previous.revision + 1 if previous else 1,
            created_at=self.now,
            created_by=self.ctx.principal,
        )

    async def append(self, row: Revision) -> Ref:
        await (await self.unit.repository(type(row))).append(row, row.revision - 1)
        return ref(row)

    async def audit(self, outcome: JsonObject) -> None:
        await self.policy.change_record(self.unit, self.ctx, self.decision, outcome)


class ReviewRefusal(PolicyDenied):
    """Signal a failed review check before the first domain write.

    The knowledge writer records it as a refusal; anywhere else it is an ordinary access denial.
    """

    def __init__(self, reason: str, disregarded: list[JsonValue] | None = None) -> None:
        super().__init__(reason)
        self.disregarded = disregarded or []


async def execute(
    policy: Enforcement,
    ctx: RequestContext,
    action: str,
    target: Ref,
    command: Command,
    effect: Callable[[Writer], Awaitable[Ref | None]],
) -> Ref:
    """Commit hold and review refusals before raising them. Replays never repeat a domain effect."""
    if command.tenant != ctx.tenant or command.created_by != ctx.principal or command.revision != 1:
        raise InvalidValue("Command identity mismatch.")
    fingerprint = digest([action, ctx.principal, asdict(target), command.digest])
    keys = (
        ("knowledge-request", digest([ctx.principal, ctx.request_id])),
        ("knowledge-key", digest([ctx.principal, command.idempotency_key])),
    )
    async with Writes(policy).authorised(ctx, action, target, write=True) as (unit, decision):
        state = await unit.security()
        receipt = None
        for namespace, key in keys:
            stored = await state.get(namespace, key)
            if stored is not None:
                if stored.unpack()["fingerprint"] != fingerprint:
                    raise StorageConflict("Knowledge request reused with different arguments.")
                receipt = stored
        if receipt is None:
            writer = Writer(policy, ctx, unit, decision, policy.clock.now())
            try:
                result = await effect(writer)
            except ReviewRefusal as refusal:
                receipt = JsonObject(
                    {
                        "fingerprint": fingerprint,
                        "result": None,
                        "denial": str(refusal),
                        "disregarded": refusal.disregarded,
                    }
                )
                status = "refused"
            else:
                receipt = JsonObject(
                    {"fingerprint": fingerprint, "result": asdict(result) if result else None}
                )
                status = "committed" if result else "refused by legal hold"
            await writer.audit(
                JsonObject(
                    receipt.unpack()
                    | {
                        "request": ctx.request_id,
                        "reason": getattr(command, "reason", None),
                        "status": status,
                    }
                )
            )
        for namespace, key in keys:
            if await state.get(namespace, key) is None:
                await state.put(namespace, key, receipt)
        raw = receipt.unpack()["result"]
        if isinstance(raw, dict):
            return Ref(str(raw["kind"]), str(raw["id"]), int(str(raw["revision"])), ctx.tenant)
        denial = receipt.unpack().get("denial")
    if isinstance(denial, str):
        raise PolicyDenied(denial)
    raise StorageConflict("A legal hold prevents deletion of this target.")
