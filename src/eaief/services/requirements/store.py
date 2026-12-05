"""Authorised, replayable revision writes in one tenant transaction."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import TypeVar

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import SnapshotConflict, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import Event, JsonObject, PolicyDecision, Revision, RevisionNotice
from eaief.ports import SecurityUnit, transaction
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import authority

R = TypeVar("R", bound=Revision)
KINDS = {
    "spc": "specification",
    "prf": "requirement_profile",
    "gap": "gap",
    "suf": "gate",
    "evd": "evidence",
    "tsk": "task",
    "val": "validation",
}


def reference(row: Revision) -> Ref:
    return Ref(KINDS.get(row.prefix, "other_registered"), row.id, row.revision, row.tenant)


async def notice(
    unit: SecurityUnit,
    policy: Enforcement,
    ctx: RequestContext,
    record: Revision,
    name: str,
    reason: str,
    evidence: tuple[Ref, ...] = (),
) -> None:
    now = policy.clock.now()
    await (await unit.outbox()).append(
        Event(
            id=policy.ids.new("evt"),
            revision=1,
            tenant=ctx.tenant,
            createdat=now,
            createdby=ctx.principal,
            source="urn:eaief:requirements",
            subject=record.id,
            time=now,
            type=f"eaief.{name}.v1",
            data=RevisionNotice(
                kind="revision", record=reference(record), evidence=evidence, reason=reason
            ),
        )
    )


class Writes:
    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    @asynccontextmanager
    async def authorised(
        self, ctx: RequestContext, action: str, target: Ref, *, write: bool
    ) -> AsyncIterator[tuple[SecurityUnit, PolicyDecision]]:
        decision = await self.policy.enforce(ctx, action, target)
        async with transaction(self.policy.store, ctx, write=write) as unit:
            current = await authority(unit, ctx)
            binding = await (await unit.security()).get("identity-decision", decision.id)
            if (
                current.caller is None
                or current.address != decision.policy_epoch
                or binding is None
                or binding.unpack().get("binding") != current.binding
            ):
                raise SnapshotConflict("Authority changed before the operation.")
            yield unit, decision

    @staticmethod
    async def previous(
        unit: SecurityUnit, ctx: RequestContext, action: str, fingerprint: str, model: type[R]
    ) -> R | None:
        key = digest([ctx.principal, ctx.request_id])
        prior = await (await unit.security()).get("requirement-request", key)
        if prior is None:
            return None
        row = prior.unpack()
        if row["action"] != action or row["fingerprint"] != fingerprint:
            raise StorageConflict("The request already has different arguments.")
        return await (await unit.repository(model)).get(
            Ref(
                KINDS.get(model.prefix, "other_registered"),
                str(row["id"]),
                int(str(row["revision"])),
                ctx.tenant,
            )
        )

    async def run(
        self,
        ctx: RequestContext,
        action: str,
        target: Ref,
        fingerprint: str,
        model: type[R],
        effect: Callable[[SecurityUnit], Awaitable[R]],
        replay: Callable[[SecurityUnit, R], Awaitable[None]] | None = None,
    ) -> R:
        async with self.authorised(ctx, action, target, write=True) as (unit, decision):
            prior = await self.previous(unit, ctx, action, fingerprint, model)
            if prior is not None:
                if replay is not None:
                    await replay(unit, prior)
                return prior
            record = await effect(unit)
            await (await unit.security()).put(
                "requirement-request",
                digest([ctx.principal, ctx.request_id]),
                JsonObject(
                    {
                        "action": action,
                        "fingerprint": fingerprint,
                        "id": record.id,
                        "revision": record.revision,
                    }
                ),
            )
            await self.policy.change_record(
                unit, ctx, decision, JsonObject({"result": asdict(reference(record))})
            )
            return record
