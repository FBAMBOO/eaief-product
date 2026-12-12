"""Typed roles for kernel references whose destination aggregate is known."""

from dataclasses import dataclass
from typing import Annotated

from pydantic import GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic_core import CoreSchema, core_schema

from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import parse_id
from eaief.kernel.refs import Ref

from .base import UUID7, JSONSchema


@dataclass(frozen=True, slots=True)
class ReferenceTarget:
    """Constrain a kernel reference to one kind and identifier prefix on both boundaries."""

    kind: str
    prefix: str

    def check(self, value: Ref) -> Ref:
        """Return a reference to this target, or raise InvalidValue for a wrong kind or ID."""
        if value.kind != self.kind:
            raise InvalidValue("Unexpected kind for this revision reference.")
        parse_id(value.id, expected_prefix=self.prefix)
        return value

    def __get_pydantic_core_schema__(
        self, source: type[Ref], handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        return core_schema.no_info_after_validator_function(self.check, handler(source))

    def __get_pydantic_json_schema__(
        self, schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JSONSchema:
        return {
            **handler(schema),
            "properties": {
                "kind": {"const": self.kind},
                "id": {"pattern": f"^{self.prefix}_{UUID7}$"},
            },
        }


ActionIntentRef = Annotated[Ref, ReferenceTarget("other_registered", "act")]
AdapterRef = Annotated[Ref, ReferenceTarget("adapter", "adp")]
ApprovalRef = Annotated[Ref, ReferenceTarget("approval", "apr")]
ApprovalRequestRef = Annotated[Ref, ReferenceTarget("approval_request", "arq")]
BudgetRef = Annotated[Ref, ReferenceTarget("other_registered", "bdg")]
CapabilityRef = Annotated[Ref, ReferenceTarget("capability", "cap")]
ClaimRef = Annotated[Ref, ReferenceTarget("other_registered", "clm")]
ClaimAssessmentRef = Annotated[Ref, ReferenceTarget("other_registered", "asm")]
CommandRef = Annotated[Ref, ReferenceTarget("other_registered", "cmd")]
ConflictRef = Annotated[Ref, ReferenceTarget("conflict", "cnf")]
ContextRef = Annotated[Ref, ReferenceTarget("context", "ctx")]
DeliveryRef = Annotated[Ref, ReferenceTarget("other_registered", "dlv")]
EvidenceRef = Annotated[Ref, ReferenceTarget("evidence", "evd")]
RelationRef = Annotated[Ref, ReferenceTarget("relation", "rel")]
ExecutionRef = Annotated[Ref, ReferenceTarget("execution", "exe")]
GateRef = Annotated[Ref, ReferenceTarget("gate", "suf")]
GapRef = Annotated[Ref, ReferenceTarget("gap", "gap")]
HandoffRef = Annotated[Ref, ReferenceTarget("handoff", "hnd")]
InformationRef = Annotated[Ref, ReferenceTarget("information", "obj")]
ObservationRef = Annotated[Ref, ReferenceTarget("model_observation", "obs")]
InputRecordRef = Annotated[Ref, ReferenceTarget("other_registered", "inp")]
KnowledgeRef = Annotated[Ref, ReferenceTarget("knowledge", "knw")]
PlanRef = Annotated[Ref, ReferenceTarget("plan", "pln")]
PolicyRef = Annotated[Ref, ReferenceTarget("policy_decision", "pol")]
ProfileRef = Annotated[Ref, ReferenceTarget("requirement_profile", "prf")]
PromptRef = Annotated[Ref, ReferenceTarget("other_registered", "prm")]
RequestRef = Annotated[Ref, ReferenceTarget("other_registered", "req")]
RequirementRef = Annotated[Ref, ReferenceTarget("other_registered", "rqt")]
RetrievalPlanRef = Annotated[Ref, ReferenceTarget("retrieval_plan", "rtp")]
SnapshotRef = Annotated[Ref, ReferenceTarget("other_registered", "snp")]
SourceRef = Annotated[Ref, ReferenceTarget("source", "src")]
SpecificationRef = Annotated[Ref, ReferenceTarget("specification", "spc")]
TaskRef = Annotated[Ref, ReferenceTarget("task", "tsk")]
ValidationRef = Annotated[Ref, ReferenceTarget("validation", "val")]
HumanStepRef = Annotated[Ref, ReferenceTarget("other_registered", "hst")]
ModeDecisionRef = Annotated[Ref, ReferenceTarget("other_registered", "deg")]
ReviewDecisionRef = Annotated[Ref, ReferenceTarget("other_registered", "rvd")]
OperationRef = Annotated[Ref, ReferenceTarget("operation", "opr")]
WorkflowRunRef = Annotated[Ref, ReferenceTarget("other_registered", "wfr")]
