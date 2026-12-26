import pytest

from eaief.adapters.models.litellm import TranslatorUnavailable
from eaief.adapters.models.validation import InvalidModelOutput, validate_output
from eaief.kernel.errors import (
    AuthenticationFailed,
    BudgetRefused,
    CommitOutcomeUnknown,
    ConfigurationError,
    DeliveryFailed,
    EAIEFError,
    IllegalTransition,
    InvalidPlugin,
    InvalidValue,
    MissingRecord,
    ObservationUnconfirmed,
    OperationTimeout,
    PolicyDenied,
    SecretUnavailable,
    SnapshotConflict,
    StorageBusy,
    StorageConflict,
    StorageError,
    StorageIntegrity,
    StorageWorkerUnavailable,
    UnknownPayloadType,
)
from eaief.kernel.source_errors import (
    DestinationRefused,
    DocumentLimit,
    InvalidDestination,
    ResponseBudgetExceeded,
    SourceRefused,
    SourceRule,
)
from eaief.model import JsonObject
from eaief.ports.action_storage import TargetClaimBusy
from eaief.ports.tool_dispatch import (
    ToolAuthorityError,
    ToolDeadlineExceeded,
    ToolFenceMismatch,
    ToolObservationUnavailable,
    ToolOutcomeUnknown,
    ToolTargetRefused,
    ToolUnsupported,
)
from eaief.services.knowledge.records import ReviewRefusal
from eaief.services.knowledge.use import UseRefused
from eaief.services.planning.intents import ExecutionAppeared
from eaief.services.task_actions import ActionRan, ErasedBasis

pytestmark = pytest.mark.unit

CASES = [
    (CommitOutcomeUnknown, "commit-outcome-unknown", "Commit outcome unknown", 504),
    (OperationTimeout, "operation-timeout", "Operation timed out", 504),
    (PolicyDenied, "policy-denied", "Access denied", 403),
    (ReviewRefusal, "policy-denied", "Access denied", 403),
    (AuthenticationFailed, "authentication-failed", "Authentication failed", 401),
    (DeliveryFailed, "delivery-failed", "Event delivery failed", 503),
    (StorageError, "storage-error", "Storage failure", 500),
    (MissingRecord, "record-not-found", "Record unavailable", 404),
    (StorageBusy, "storage-busy", "Storage temporarily busy", 503),
    (StorageConflict, "storage-conflict", "Storage conflict", 409),
    (TargetClaimBusy, "storage-conflict", "Storage conflict", 409),
    (ExecutionAppeared, "record-not-found", "Record unavailable", 404),
    (ErasedBasis, "record-not-found", "Record unavailable", 404),
    (ActionRan, "storage-conflict", "Storage conflict", 409),
    (UseRefused, "record-not-found", "Record unavailable", 404),
    (SnapshotConflict, "storage-conflict", "Storage conflict", 409),
    (StorageIntegrity, "storage-integrity", "Stored data failed verification", 500),
    (IllegalTransition, "illegal-transition", "Illegal state transition", 409),
    (UnknownPayloadType, "unknown-payload-type", "Unknown payload type", 422),
    (EAIEFError, "internal-error", "Internal error", 500),
    (InvalidValue, "invalid-value", "Invalid value", 422),
    (ConfigurationError, "invalid-configuration", "Invalid configuration", 400),
    (SecretUnavailable, "secret-unavailable", "Secret unavailable", 503),
    (InvalidPlugin, "invalid-plugin", "Invalid plugin", 422),
]


TOOL_CASES = [
    (ToolAuthorityError, "tool-authority", "No current tool authority", 500),
    (ToolFenceMismatch, "tool-fence-mismatch", "The tool fence is stale or mismatched", 500),
    (ToolDeadlineExceeded, "tool-deadline", "The tool call deadline has passed", 504),
    (
        ToolUnsupported,
        "tool-unsupported",
        "The installed tool does not support this operation",
        500,
    ),
    (ToolOutcomeUnknown, "tool-outcome-unknown", "The external outcome is uncertain", 500),
    (
        ToolObservationUnavailable,
        "tool-observation-unavailable",
        "The tool observation is unavailable",
        500,
    ),
    (ToolTargetRefused, "tool-target-refused", "The external system refused the operation", 500),
]


@pytest.mark.parametrize(("cls", "code", "title", "status"), TOOL_CASES)
def test_tool_problem_details_use_fixed_public_text(cls, code, title, status):
    error = (
        cls(JsonObject({"observation": "Synthetic sample"})) if cls is ToolTargetRefused else cls()
    )
    assert error.problem_details(instance="urn:request:sample") == {
        "type": f"urn:eaief:problem:{code}",
        "title": title,
        "status": status,
        "detail": title,
        "instance": "urn:request:sample",
    }


SOURCE_CASES = [
    (
        ResponseBudgetExceeded,
        SourceRule.MAX_SNAPSHOT_BYTES,
        "source-response-budget",
        "Source response exceeds the byte budget",
        403,
    ),
    (SourceRefused, SourceRule.AUTHORITY, "source-refused", "Source observation refused", 403),
    (
        DestinationRefused,
        SourceRule.ADDRESS,
        "destination-refused",
        "Source destination refused",
        403,
    ),
    (
        InvalidDestination,
        SourceRule.HOST,
        "invalid-source-destination",
        "Invalid source destination",
        400,
    ),
]


@pytest.mark.parametrize(("cls", "rule", "code", "title", "status"), SOURCE_CASES)
def test_source_problem_details_expose_only_the_fixed_rule(cls, rule, code, title, status):
    failure = cls(rule)
    assert failure.problem_details(instance="urn:request:sample") == {
        "type": f"urn:eaief:problem:{code}",
        "title": title,
        "status": status,
        "detail": f"Source refused by {rule.value}.",
        "instance": "urn:request:sample",
    }


def test_every_error_class_has_a_problem_contract():
    def subclasses(cls):
        return {child for direct in cls.__subclasses__() for child in {direct, *subclasses(direct)}}

    special = {
        BudgetRefused,
        DocumentLimit,
        InvalidModelOutput,
        ObservationUnconfirmed,
        StorageWorkerUnavailable,
        TranslatorUnavailable,
    }
    assert {cls for cls, *_ in (*CASES, *SOURCE_CASES, *TOOL_CASES)} | special == {
        EAIEFError,
        *subclasses(EAIEFError),
    }


def test_storage_worker_problem_has_only_fixed_public_text_and_supplied_instance():
    error = StorageWorkerUnavailable()
    expected = {
        "type": "urn:eaief:problem:storage-worker-unavailable",
        "title": "Storage worker unavailable",
        "status": 503,
        "detail": "The storage worker could not start.",
    }
    assert error.problem_details() == expected
    assert error.problem_details(instance="urn:request:sample") == {
        **expected,
        "instance": "urn:request:sample",
    }


def test_budget_refusal_problem_exposes_only_the_level_and_dimension():
    refusal = BudgetRefused("tenant", "tokens")
    assert (refusal.level, refusal.dimension) == ("tenant", "tokens")
    expected = {
        "type": "urn:eaief:problem:budget-refused",
        "title": "Budget reservation refused",
        "status": 409,
        "detail": "The tenant budget cannot admit the tokens charge.",
    }
    assert refusal.problem_details() == expected
    assert refusal.problem_details(instance="urn:request:sample") == {
        **expected,
        "instance": "urn:request:sample",
    }


def test_translator_unavailable_problem():
    assert TranslatorUnavailable().problem_details(instance="urn:request:sample") == {
        "type": "urn:eaief:problem:translator-unavailable",
        "title": "Model translator unavailable",
        "status": 503,
        "detail": "The offline LiteLLM translator is unavailable. Prepare a replacement.",
        "instance": "urn:request:sample",
    }


def test_unconfirmed_observation_problem_requires_local_readback():
    identity = "obs_01941f29-7c00-7000-8000-000000000000"
    error = ObservationUnconfirmed(identity)
    assert error.observation == identity and error.retryable is False
    assert error.problem_details(instance="urn:request:sample") == {
        "type": "urn:eaief:problem:observation-unconfirmed",
        "title": "Model observation unconfirmed",
        "status": 503,
        "detail": "The observation could not be confirmed. Read back its identity.",
        "instance": "urn:request:sample",
        "observation": identity,
        "retryable": False,
    }


def test_invalid_model_output_problem_preserves_raw_text_only_on_the_exception():
    schema = JsonObject({"type": "integer"})
    raw = '"Synthetic confidential response"'
    with pytest.raises(InvalidModelOutput) as caught:
        validate_output(raw, schema)
    assert caught.value.raw_output == raw
    assert caught.value.problem_details(instance="urn:request:sample") == {
        "type": "urn:eaief:problem:invalid-model-output",
        "title": "Invalid model output",
        "status": 422,
        "detail": "The model response does not satisfy the requested schema.",
        "instance": "urn:request:sample",
    }
    assert validate_output("4", schema) is None


@pytest.mark.parametrize(("cls", "code", "title", "status"), CASES)
def test_problem_details(cls, code, title, status):
    error = cls(*(["support-lost"] if cls is UseRefused else []), "Public detail.")
    expected = {
        "type": f"urn:eaief:problem:{code}",
        "title": title,
        "status": status,
        "detail": "Public detail.",
    }
    assert error.problem_details() == expected
    assert error.problem_details(instance="urn:request:sample") == {
        **expected,
        "instance": "urn:request:sample",
    }


def test_document_limit_problem():
    assert DocumentLimit("nesting").problem_details() == {
        "type": "urn:eaief:problem:document-limit",
        "title": "Document refused",
        "status": 422,
        "detail": "Document refused by nesting.",
    }
