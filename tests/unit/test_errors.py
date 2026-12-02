import pytest

from eaief.kernel.errors import (
    AuthenticationFailed,
    ConfigurationError,
    DeliveryFailed,
    EAIEFError,
    IllegalTransition,
    InvalidPlugin,
    InvalidValue,
    MissingRecord,
    OperationTimeout,
    PolicyDenied,
    SecretUnavailable,
    StorageBusy,
    StorageConflict,
    StorageError,
    StorageIntegrity,
    UnknownPayloadType,
)

pytestmark = pytest.mark.unit

CASES = [
    (OperationTimeout, "operation-timeout", "Operation timed out", 504),
    (PolicyDenied, "policy-denied", "Access denied", 403),
    (AuthenticationFailed, "authentication-failed", "Authentication failed", 401),
    (DeliveryFailed, "delivery-failed", "Event delivery failed", 503),
    (StorageError, "storage-error", "Storage failure", 500),
    (MissingRecord, "record-not-found", "Record unavailable", 404),
    (StorageBusy, "storage-busy", "Storage temporarily busy", 503),
    (StorageConflict, "storage-conflict", "Storage conflict", 409),
    (StorageIntegrity, "storage-integrity", "Stored data failed verification", 500),
    (IllegalTransition, "illegal-transition", "Illegal state transition", 409),
    (UnknownPayloadType, "unknown-payload-type", "Unknown payload type", 422),
    (EAIEFError, "internal-error", "Internal error", 500),
    (InvalidValue, "invalid-value", "Invalid value", 422),
    (ConfigurationError, "invalid-configuration", "Invalid configuration", 400),
    (SecretUnavailable, "secret-unavailable", "Secret unavailable", 503),
    (InvalidPlugin, "invalid-plugin", "Invalid plugin", 422),
]


def test_every_error_class_has_a_problem_contract():
    def subclasses(cls):
        return {child for direct in cls.__subclasses__() for child in {direct, *subclasses(direct)}}

    assert {cls for cls, *_ in CASES} == {EAIEFError, *subclasses(EAIEFError)}


@pytest.mark.parametrize(("cls", "code", "title", "status"), CASES)
def test_problem_details(cls, code, title, status):
    error = cls("Public detail.")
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
