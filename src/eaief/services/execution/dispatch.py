"""Bind one live journal entry to one transfer under a store-backed target claim."""

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import cast

import anyio
from pydantic import SecretStr

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, StorageConflict
from eaief.kernel.refs import Ref
from eaief.kernel.secrets import SecretReference
from eaief.model import (
    ActionIntent,
    BudgetQuantity,
    Capability,
    Execution,
    JsonObject,
    Lease,
    Receipt,
)
from eaief.ports import transaction
from eaief.ports.action_storage import action_data
from eaief.ports.tool_dispatch import (
    BindableTool,
    ToolAuthorityError,
    ToolDeadlineExceeded,
    ToolFenceMismatch,
    ToolGrant,
    ToolHandoff,
    ToolMethod,
    ToolPhase,
    _dispatch_scope,
)
from eaief.services.policy import Enforcement

from .journal import Point, current_execution, execution_ref, require_fence

AUTHORIZATIONS: Mapping[ToolPhase, Point] = {
    "submit": Point.SUBMIT_AUTHORIZED,
    "replay": Point.REPLAY_AUTHORIZED,
    "cancel": Point.CANCEL_AUTHORIZED,
    "readback": Point.READBACK_AUTHORIZED,
    "status": Point.STATUS_AUTHORIZED,
    "compensate": Point.COMPENSATE_AUTHORIZED,
}


@dataclass(frozen=True, slots=True)
class ToolRoute:
    """Operator-supplied destination, risk floor, charge and observation limits for a target."""

    domain: str
    destination: Ref
    minimum_classification: str
    minimum_scope: str
    charge: BudgetQuantity
    stage: str
    lease_seconds: int
    timeout_seconds: int
    observation_limit: int
    replay_limit: int
    output_bytes: int
    credentials: Mapping[str, SecretReference]
    read_credentials: Mapping[str, SecretReference]
    authoritative_absence: bool
    definite_refusal: Callable[[JsonObject], bool] | None = None

    def __post_init__(self) -> None:
        if (
            not self.domain
            or not self.stage
            or self.timeout_seconds < 1
            or self.lease_seconds < 1
            or self.observation_limit < 1
            or self.replay_limit < 0
            or self.output_bytes < 1
            or self.charge.decimal() <= 0
        ):
            raise ConfigurationError("The governed tool route has invalid bounds.")


class TransferGate:
    """An issuing broker creates a fresh gate inside its target interlock for each call."""

    def __init__(
        self,
        policy: Enforcement,
        ctx: RequestContext,
        lease: Lease,
        capability: Capability,
        phase: ToolPhase,
        row: Execution,
        intent: ActionIntent,
        deadline: datetime,
        credentials: Mapping[str, SecretStr],
    ) -> None:
        if intent.action_digest is None:
            raise ToolAuthorityError()
        self.policy, self.ctx, self.lease, self.capability = policy, ctx, lease, capability
        self.payload = ToolHandoff(
            phase,
            row,
            intent,
            intent.action_digest,
            intent.idempotency_key,
            lease.fence,
            deadline,
            credentials,
        )
        self.grant = ToolGrant()
        self.task: int | None = None
        self.spent = False
        self.transferred = False

    @asynccontextmanager
    async def open(
        self,
        grant: ToolGrant,
        context: RequestContext,
        method: ToolMethod,
        execution: Ref | None,
        intent: ActionIntent | None,
        fence: int | None,
    ) -> AsyncIterator[ToolHandoff]:
        hand = self.payload
        expected_method = "submit" if hand.phase == "replay" else hand.phase
        if (
            self.task != anyio.get_current_task().id
            or grant is not self.grant
            or self.spent
            or context != self.ctx
            or method != expected_method
            or (hand.phase == "replay" and not self.capability.supports_idempotency)
        ):
            raise ToolAuthorityError()
        expected_ref = (
            hand.execution.compensates if method == "compensate" else execution_ref(hand.execution)
        )
        if execution != (None if method == "submit" else expected_ref):
            raise ToolAuthorityError()
        if intent != (hand.intent if method in ("submit", "compensate") else None):
            raise ToolAuthorityError()
        if fence != (hand.fence if method == "submit" else None):
            raise ToolFenceMismatch()
        self.spent = True
        async with transaction(self.policy.store, context, write=False) as unit:
            row = await current_execution(unit, execution_ref(hand.execution))
            if row != hand.execution:
                raise ToolFenceMismatch()
            data = await action_data(unit)
            marker = await data.get("execution-journal", row.id, row.revision)
            if (
                marker is None
                or marker.document.unpack().get("point") != AUTHORIZATIONS[hand.phase].value
                or row.intent
                != Ref("other_registered", hand.intent.id, hand.intent.revision, hand.intent.tenant)
                or row.idempotency_key != hand.idempotency_key
                or hand.intent.capability
                != Ref(
                    "capability",
                    self.capability.id,
                    self.capability.revision,
                    self.capability.tenant,
                )
            ):
                raise ToolAuthorityError()
            try:
                await require_fence(unit, row, self.lease, self.policy.clock.now())
            except StorageConflict:
                raise ToolFenceMismatch() from None
        now = self.policy.clock.now()
        if now >= self.lease.expires_at:
            raise ToolFenceMismatch()
        remaining = (hand.deadline - now).total_seconds()
        if remaining <= 0:
            raise ToolDeadlineExceeded()
        try:
            with anyio.fail_after(remaining):
                self.transferred = True
                yield hand
                if self.policy.clock.now() >= hand.deadline:
                    raise ToolDeadlineExceeded()
        except TimeoutError:
            raise ToolDeadlineExceeded() from None

    async def dispatch(self, adapter: BindableTool) -> Execution | Receipt:
        hand = self.payload
        remaining = (hand.deadline - self.policy.clock.now()).total_seconds()
        if remaining <= 0:
            raise ToolDeadlineExceeded()
        try:
            with anyio.fail_after(remaining):
                return await self._invoke(adapter)
        except TimeoutError:
            raise ToolDeadlineExceeded() from None

    async def _invoke(self, adapter: BindableTool) -> Execution | Receipt:
        hand = self.payload
        bound = adapter.bind(self.grant)
        if bound is adapter:
            raise ToolAuthorityError()
        self.task = anyio.get_current_task().id
        try:
            with _dispatch_scope(self):
                if hand.phase in ("submit", "replay"):
                    result: Execution | Receipt = await bound.submit(
                        self.ctx, hand.intent, hand.fence
                    )
                elif hand.phase == "compensate":
                    result = await bound.compensate(
                        self.ctx, cast(Ref, hand.execution.compensates), hand.intent
                    )
                elif hand.phase == "cancel":
                    result = await bound.cancel(self.ctx, execution_ref(hand.execution))
                elif hand.phase == "status":
                    result = await bound.status(self.ctx, execution_ref(hand.execution))
                else:
                    result = await bound.readback(self.ctx, execution_ref(hand.execution))
            if not self.spent:
                raise ToolAuthorityError()
            return result
        finally:
            self.task = None
