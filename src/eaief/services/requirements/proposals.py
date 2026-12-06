"""Untrusted, budgeted model proposals. Identity, authorship and lifecycle stay local."""

from dataclasses import dataclass
from typing import Literal, Self, TypeVar

from pydantic import model_validator

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import EvidenceRule, JsonObject, Predicate
from eaief.model.base import Text, Value
from eaief.model.output import InvalidModelOutput, validate_output
from eaief.model.tasks import Ambiguity, EvidenceSelector, validate_requirement_predicate
from eaief.ports import ModelProvider
from eaief.services.budget import BudgetedCalls, CallBudget
from eaief.services.budget.calls import DirectTaskModel
from eaief.services.policy import Enforcement


class SpecificationDraft(Value):
    task_type: Text
    objective: Text
    subjects: tuple[Text, ...]
    constraints: tuple[Text, ...]
    criteria: tuple[Text, ...]
    fields: JsonObject
    ambiguities: tuple[Ambiguity, ...]

    @model_validator(mode="after")
    def _unresolved(self) -> Self:
        if any(item.field in self.fields.unpack() for item in self.ambiguities):
            raise InvalidValue("An ambiguous field cannot also have a proposed value.")
        return self


class RequirementDraft(Value):
    description: Text
    priority: Literal["required", "conditional", "optional"]
    predicate: Predicate | None = None
    evidence_rule: EvidenceRule
    selector: EvidenceSelector

    @model_validator(mode="after")
    def _predicate(self) -> Self:
        validate_requirement_predicate(self.priority, self.predicate)
        return self


class ProfileDraft(Value):
    requirements: tuple[RequirementDraft, ...]


D = TypeVar("D", bound=Value)


@dataclass(frozen=True)
class ProposalModel:
    provider: ModelProvider
    calls: BudgetedCalls
    resource: Ref
    model: str
    classification: str

    async def propose(
        self,
        policy: Enforcement,
        ctx: RequestContext,
        budget: CallBudget,
        source: Ref,
        output: type[D],
    ) -> D:
        if policy is not self.calls.ledger.policy:
            raise InvalidValue("The proposal and its budget must use the same policy service.")
        if output is not SpecificationDraft and output is not ProfileDraft:
            raise InvalidValue("A task proposal requires a registered proposal form.")
        chunks = await self.calls.complete(
            ctx,
            budget,
            DirectTaskModel(self.provider, self.resource, self.model, self.classification),
            source,
            proposal=output,
        )
        schema = JsonObject(output.model_json_schema())
        raw = "".join(c.text for c in chunks)
        if not chunks or not chunks[-1].final or any(c.final for c in chunks[:-1]):
            raise InvalidModelOutput("The model returned an incomplete proposal.", raw)
        validate_output(raw, schema)
        try:
            return output.model_validate_json(raw)
        except InvalidValue:
            raise InvalidModelOutput("The proposal violates its field constraints.", raw) from None
