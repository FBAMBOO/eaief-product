"""Reserve and complete one immutable observation identity around a provider exchange."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    BudgetRefused,
    EAIEFError,
    InvalidValue,
    MissingRecord,
    ObservationUnconfirmed,
    PolicyDenied,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import (
    Event,
    IdempotencyEntry,
    JsonObject,
    ModelInputRecord,
    ModelObservation,
    PolicyDecision,
    RevisionNotice,
    TokenUsage,
)
from eaief.model.governance import ModelCallDetails, ObservationCost
from eaief.model.policy import reference
from eaief.ports.budget_storage import budget_data
from eaief.ports.context_call import ContextBudgetAdmission, booking_evidence
from eaief.ports.storage import Store, UnitOfWork, transaction

from .accounting import PriceTable

Outcome = Literal["completed", "failed", "cancelled", "timed_out"]
UNKNOWN = TokenUsage(basis="unknown", count=None)


@dataclass
class CompletionReservation:
    """The egress writer owns revision one. Only an acknowledged terminal write releases a result."""

    store: Store
    clock: Clock
    prices: PriceTable
    context: RequestContext
    identity: str
    model: str
    adapter: str
    version: str
    classification: str | None
    input_record: ModelInputRecord
    ids: IdGenerator
    verify_input: Callable[[UnitOfWork], Awaitable[None]] | None = None
    context_text: str | None = None
    initial: ModelObservation | None = None
    attempted: bool = False
    ready: bool = False
    finishing: bool = False

    previous_attempts: tuple[JsonObject, ...] = ()
    reserve_budget: ContextBudgetAdmission | None = None
    before_send_refusal: EAIEFError | None = None

    def reference(self, *, completed: bool = False) -> Ref:
        if self.initial is None:
            raise ObservationUnconfirmed(self.identity)
        return Ref(
            "model_observation",
            self.identity,
            self.initial.revision + int(completed),
            self.context.tenant,
        )

    def retrying(self, status: int) -> None:
        if self.initial is None or self.initial.egress_decision is None:
            raise ObservationUnconfirmed(self.identity)
        self.previous_attempts += (
            JsonObject(
                {
                    "status": status,
                    "outcome": "retryable_status",
                    "retry_reason": "transient_provider_status",
                    "decision": self.initial.egress_decision.id,
                    "usage_basis": "unknown",
                }
            ),
        )
        self.attempted = False

    async def stage(self, unit: UnitOfWork, decision: PolicyDecision) -> None:
        """Append the exact input and reservation in the same writer as the policy record."""
        ctx = self.context
        if self.verify_input is not None and (
            decision.effect == "permit" or self.input_record.context is not None
        ):
            try:
                await self.verify_input(unit)
            except (MissingRecord, PolicyDenied, StorageConflict, StorageIntegrity):
                if self.input_record.context is not None and self.initial is None:
                    self.before_send_refusal = PolicyDenied(
                        "Context verification failed before reservation. The model call was not made."
                    )
                raise
        if self.reserve_budget is not None and self.initial is None and decision.effect == "permit":
            try:
                await self.reserve_budget(unit)
            except BudgetRefused as refusal:
                # Commit the ledger's refusal receipt without creating a model input or observation.
                self.before_send_refusal = refusal
                return
            except (InvalidValue, StorageConflict) as refusal:
                self.before_send_refusal = refusal
                raise
        details = ModelCallDetails(
            state="incomplete" if decision.effect == "permit" else "denied",
            adapter=self.adapter,
            adapter_version=self.version,
            classification=self.classification,
            reported_model=None,
            prompt_tokens=UNKNOWN,
            completion_tokens=UNKNOWN,
            cost=ObservationCost(basis="unknown", amount=None, currency=None, effective=None),
            finish_reason=None,
            attempts=self.previous_attempts,
            elapsed_seconds=0.0,
            tool_calls=(),
        )
        previous_revision = self.initial.revision if self.initial else 0
        initial = ModelObservation(
            id=self.identity,
            tenant=ctx.tenant,
            created_by=ctx.principal,
            revision=previous_revision + 1,
            created_at=self.input_record.observed_at,
            model=self.model,
            input_record=Ref("other_registered", self.input_record.id, 1, ctx.tenant),
            output=None,
            unobservable=("provider output and usage",),
            egress_decision=reference(decision),
            call=details,
        )
        if previous_revision == 0:
            await (await unit.repository(ModelInputRecord)).append(self.input_record, 0)
        await (await unit.repository(ModelObservation)).append(initial, previous_revision)
        if previous_revision == 0 and details.state == "incomplete":
            now = self.clock.now()
            holds = booking_evidence(ctx)
            for hold in holds:
                current = await (await budget_data(unit)).current(hold.id)
                if (
                    current.created_by != ctx.principal
                    or current.revision != hold.revision
                    or current.state != "reserved"
                    or current.expires_at <= now
                ):
                    raise StorageConflict("A model booking requires a live budget hold.")
                bindings = await unit.idempotency("budget.model")
                previous = await bindings.lookup(hold.id)
                if previous is None:
                    await bindings.bind(
                        IdempotencyEntry(
                            key=hold.id,
                            fingerprint=current.digest,
                            result=Ref("model_observation", self.identity, 1, ctx.tenant),
                        )
                    )
                else:
                    # One retrieval can cover several embeddings. Recover conservatively
                    # when one observation cannot describe the entire charge.
                    multiple = await unit.idempotency("budget.multiple")
                    if await multiple.lookup(hold.id) is None:
                        await multiple.bind(previous)
            event = Event(
                id=self.ids.new("evt"),
                tenant=ctx.tenant,
                revision=1,
                createdby=ctx.principal,
                createdat=now,
                time=now,
                source="urn:eaief:model",
                subject=self.identity,
                type="eaief.model.invoked.v1",
                data=RevisionNotice(
                    kind="revision",
                    record=Ref("model_observation", self.identity, 1, ctx.tenant),
                    evidence=(initial.input_record, reference(decision), *holds),
                    reason="booked_as_sent",
                ),
            )
            await (await unit.outbox()).append(event)
        self.initial = initial

    async def confirmed(self, unit: UnitOfWork, decision: Ref) -> bool:
        """Verify the reservation and its exact input independently of the writer's objects."""
        initial = self.initial
        if initial is None or initial.egress_decision != decision:
            return False
        ref = self.reference()
        observed = await (await unit.repository(ModelObservation)).get(ref)
        source = await (await unit.repository(ModelInputRecord)).get(initial.input_record)
        return observed.digest == initial.digest and source.digest == self.input_record.digest

    async def denied(self, decision_id: str | None) -> bool:
        initial = self.initial
        if (
            initial is None
            or initial.call is None
            or initial.call.state != "denied"
            or initial.egress_decision is None
            or initial.egress_decision.id != decision_id
        ):
            return False
        try:
            async with transaction(self.store, self.context, write=False) as unit:
                return await self.confirmed(unit, initial.egress_decision)
        except Exception:
            return False

    async def finish(
        self,
        state: Outcome,
        *,
        output: str | None = None,
        reason: str,
        reported_model: str | None = None,
        prompt: TokenUsage = UNKNOWN,
        completion: TokenUsage = UNKNOWN,
        tools: tuple[JsonObject, ...] = (),
        status: int | None = None,
        output_complete: bool | None = None,
        unpriced_usage: bool = False,
        total: TokenUsage | None = None,
    ) -> None:
        initial = self.initial
        if initial is None:
            raise ObservationUnconfirmed(self.identity)
        self.finishing = True
        try:
            now = self.clock.now()
            counts = {"input": prompt, "output": completion}
            if total is not None:
                counts["total"] = total
            charge = self.prices.charge(
                self.model,
                initial.created_at.date(),
                counts,
                unreported_attempt=bool(self.previous_attempts) or unpriced_usage,
            )
            attempts = self.previous_attempts + (
                (
                    JsonObject(
                        {
                            "status": status,
                            "outcome": reason,
                            "retry_reason": None,
                            "decision": initial.egress_decision.id
                            if initial.egress_decision
                            else None,
                            "prompt_tokens": prompt.count,
                            "prompt_basis": prompt.basis,
                            "completion_tokens": completion.count,
                            "completion_basis": completion.basis,
                            "total_tokens": total.count if total else None,
                        }
                    ),
                )
                if self.attempted
                else ()
            )
            details = ModelCallDetails(
                state=state,
                adapter=self.adapter,
                adapter_version=self.version,
                classification=self.classification,
                reported_model=reported_model,
                prompt_tokens=UNKNOWN if self.previous_attempts else prompt,
                completion_tokens=UNKNOWN if self.previous_attempts else completion,
                cost=ObservationCost(
                    basis=charge.basis,
                    amount=charge.amount,
                    currency=charge.currency,
                    effective=charge.effective,
                ),
                finish_reason=reason,
                attempts=attempts,
                elapsed_seconds=(now - initial.created_at).total_seconds(),
                tool_calls=tools,
                output_complete=output_complete,
                total_tokens=UNKNOWN if self.previous_attempts and total is not None else total,
            )
            missing = tuple(
                name
                for name, known in (
                    ("provider model", reported_model is not None),
                    ("prompt tokens", details.prompt_tokens.count is not None),
                    ("completion tokens", details.completion_tokens.count is not None),
                )
                if not known
            )
            terminal = ModelObservation(
                id=initial.id,
                revision=initial.revision + 1,
                tenant=initial.tenant,
                created_by=initial.created_by,
                created_at=now,
                model=initial.model,
                input_record=initial.input_record,
                output=output,
                unobservable=missing,
                egress_decision=initial.egress_decision,
                call=details,
            )
            async with transaction(self.store, self.context) as unit:
                await (await unit.repository(ModelObservation)).append(terminal, initial.revision)
            return
        except Exception:
            pass
        # A driver error can mean rollback or a lost acknowledgement. The caller must read back.
        raise ObservationUnconfirmed(self.identity)
