"""Durable egress authorization and local observation reads for model adapters."""

from typing import Protocol

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, ObservationUnconfirmed, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, ModelInputRecord, ModelObservation, PolicyDecision
from eaief.ports.context_storage import context_data
from eaief.ports.storage import ModelReservationWrite, Store, transaction

from .observations import CompletionReservation


class Egress(Protocol):
    """Return the effective policy decision after its audit commits, or raise a refusal."""

    async def enforce(
        self,
        ctx: RequestContext,
        action: str,
        resource: Ref,
        *,
        attributes: JsonObject,
        reserve_model: ModelReservationWrite | None = None,
    ) -> PolicyDecision: ...


class JournalAccess:
    limitations: tuple[str, ...] = ()

    def __init__(self, store: Store, egress: Egress | None, resource: Ref) -> None:
        self.store = store
        self._egress = egress
        self._resource = resource

    @property
    def destination(self) -> Ref:
        return self._resource

    async def authorize(
        self,
        ctx: RequestContext,
        classification: str | None,
        *,
        reservation: CompletionReservation | None = None,
    ) -> Ref:
        if self._egress is None:
            raise PolicyDenied()
        # Enforcement receives the exact bound destination even for a foreign tenant or unknown class.
        attributes = JsonObject({"classification": classification})
        decision = None
        try:
            if reservation is None:
                decision = await self._egress.enforce(
                    ctx, "egress.model", self._resource, attributes=attributes
                )
            else:
                decision = await self._egress.enforce(
                    ctx,
                    "egress.model",
                    self._resource,
                    attributes=attributes,
                    reserve_model=reservation.stage,
                )
        except PolicyDenied as refusal:
            if reservation is None or await reservation.denied(refusal.decision):
                raise
        except Exception:
            pass
        if reservation is not None and reservation.before_send_refusal is not None:
            raise reservation.before_send_refusal
        if reservation is not None and decision is None:
            raise ObservationUnconfirmed(reservation.identity)
        if (
            decision is None
            or classification is None
            or decision.effect != "permit"
            or decision.obligations
            or decision.action != "egress.model"
            or decision.resource != self._resource
            or self._resource.tenant != ctx.tenant
            or decision.tenant != ctx.tenant
            or decision.principal != ctx.principal
        ):
            raise PolicyDenied()
        ref = Ref("policy_decision", decision.id, decision.revision, ctx.tenant)
        committed = None
        try:
            async with transaction(self.store, ctx, write=False) as unit:
                verified = await (await unit.repository(PolicyDecision)).get(ref)
                if reservation is None or await reservation.confirmed(unit, ref):
                    committed = verified
        except Exception:
            committed = None
        if committed is None or committed.digest != decision.digest:
            if reservation is not None:
                raise ObservationUnconfirmed(reservation.identity)
            raise PolicyDenied()
        if reservation is not None:
            reservation.ready = True
        return ref

    async def read_observation(self, ctx: RequestContext, identifier: str) -> ModelObservation:
        """Return the latest locally stored revision after the ordinary classification-aware read check.

        The whole output of a context-backed call is refused once an item of its package is erased,
        as input reproduction is (#63). The lineage is checked again after the policy decision, so
        an erasure that commits during the read is not missed; a direct prompt has no package.
        """
        result = await self._current(ctx, identifier, None)
        if result.call is None:
            raise MissingRecord("Model call unavailable.")
        ref = Ref("model_observation", result.id, result.revision, ctx.tenant)
        if self._egress is None:
            raise PolicyDenied()
        decision = await self._egress.enforce(
            ctx,
            "observation.read",
            ref,
            attributes=JsonObject({"classification": result.call.classification}),
        )
        if (
            decision.effect != "permit"
            or decision.obligations
            or decision.resource != ref
            or decision.action != "observation.read"
            or decision.principal != ctx.principal
            or decision.tenant != ctx.tenant
        ):
            raise PolicyDenied()
        return await self._current(ctx, identifier, result)

    async def _current(
        self, ctx: RequestContext, identifier: str, expected: ModelObservation | None
    ) -> ModelObservation:
        async with transaction(self.store, ctx, write=False) as unit:
            rows = await (await unit.repository(ModelObservation)).history(identifier)
            if not rows or (expected is not None and rows[-1] != expected):
                raise MissingRecord("Model call unavailable.")
            result = rows[-1]
            # A missing input record is missing lineage: refuse rather than guess (#63).
            record = await (await unit.repository(ModelInputRecord)).get(result.input_record)
            if record.context is not None and await (await context_data(unit)).erased(
                record.context
            ):
                raise MissingRecord("Model call unavailable.")
        return result
