"""Stable error codes and RFC 9457 problem documents."""

from typing import ClassVar, NotRequired, TypedDict


class ProblemDetails(TypedDict):
    """JSON representation of a product error, optionally tied to an occurrence."""

    type: str
    title: str
    status: int
    detail: str
    instance: NotRequired[str]
    decision: NotRequired[str]
    observation: NotRequired[str]
    retryable: NotRequired[bool]


class EAIEFError(Exception):
    """Base error. Supply a public detail without credentials or private inputs."""

    code: ClassVar[str] = "internal-error"
    title: ClassVar[str] = "Internal error"
    status: ClassVar[int] = 500

    def problem_details(self, *, instance: str | None = None) -> ProblemDetails:
        """Render this failure for a caller with an optional occurrence URI."""
        problem: ProblemDetails = {
            "type": f"urn:eaief:problem:{self.code}",
            "title": self.title,
            "status": self.status,
            "detail": str(self),
        }
        if instance is not None:
            problem["instance"] = instance
        return problem


class InvalidValue(EAIEFError):
    """A supplied value violates a kernel invariant."""

    code = "invalid-value"
    title = "Invalid value"
    status = 422


class ConfigurationError(EAIEFError):
    """Configuration could not be read or validated."""

    code = "invalid-configuration"
    title = "Invalid configuration"
    status = 400


class SecretUnavailable(EAIEFError):
    """A secret reference could not be resolved by its provider."""

    code = "secret-unavailable"
    title = "Secret unavailable"
    status = 503


class InvalidPlugin(EAIEFError):
    """An entry point or its manifest violates the registration contract."""

    code = "invalid-plugin"
    title = "Invalid plugin"
    status = 422


class IllegalTransition(EAIEFError):
    """The requested change is absent from the aggregate's state machine."""

    code = "illegal-transition"
    title = "Illegal state transition"
    status = 409


class UnknownPayloadType(InvalidValue):
    """No matching payload schema exists for this tenant, type and revision."""

    code = "unknown-payload-type"
    title = "Unknown payload type"


class StorageError(EAIEFError):
    """A transaction or filesystem operation failed without disclosing private inputs."""

    code = "storage-error"
    title = "Storage failure"


class StorageWorkerUnavailable(StorageError):
    """A storage worker exited before it could process its first request."""

    code = "storage-worker-unavailable"
    title = "Storage worker unavailable"
    status = 503

    def __init__(self) -> None:
        super().__init__("The storage worker could not start.")


class ObservationUnconfirmed(StorageError):
    """The call's journal write was refused or its acknowledgement was lost."""

    code = "observation-unconfirmed"
    title = "Model observation unconfirmed"
    status = 503
    retryable = False

    def __init__(self, observation: str) -> None:
        super().__init__("The observation could not be confirmed. Read back its identity.")
        self.observation = observation

    def problem_details(self, *, instance: str | None = None) -> ProblemDetails:
        problem = super().problem_details(instance=instance)
        problem["observation"] = self.observation
        problem["retryable"] = self.retryable
        return problem


class BudgetRefused(EAIEFError):
    """A limit or unit could not admit a charge; figures remain private."""

    code = "budget-refused"
    title = "Budget reservation refused"
    status = 409

    def __init__(self, level: str, dimension: str) -> None:
        self.level = level
        self.dimension = dimension
        super().__init__(f"The {level} budget cannot admit the {dimension} charge.")


class MissingRecord(StorageError):
    """The requested record is unavailable in this context."""

    code = "record-not-found"
    title = "Record unavailable"
    status = 404


class StorageConflict(StorageError):
    """A revision, request binding or ownership precondition no longer holds."""

    code = "storage-conflict"
    title = "Storage conflict"
    status = 409


class SnapshotConflict(StorageConflict):
    """A concurrent change prevented opening a consistent retrieval snapshot."""


class StorageBusy(StorageError):
    """The bounded writer wait expired. The caller can retry the transaction."""

    code = "storage-busy"
    title = "Storage temporarily busy"
    status = 503


class StorageIntegrity(StorageError):
    """Stored content does not agree with its identity, digest or chain."""

    code = "storage-integrity"
    title = "Stored data failed verification"


class PolicyDenied(EAIEFError):
    """A policy refusal with an opaque occurrence identifier and a generic public detail."""

    code = "policy-denied"
    title = "Access denied"
    status = 403

    def __init__(
        self, detail: str = "The action is not authorised.", *, decision: str | None = None
    ) -> None:
        super().__init__(detail)
        self.decision = decision

    def problem_details(self, *, instance: str | None = None) -> ProblemDetails:
        problem = super().problem_details(instance=instance)
        if self.decision is not None:
            problem["decision"] = self.decision
        return problem


class OperationTimeout(EAIEFError):
    """The configured operation deadline expired."""

    code = "operation-timeout"
    title = "Operation timed out"
    status = 504


class CommitOutcomeUnknown(EAIEFError):
    """The final commit started before expiry and its outcome is indeterminate."""

    code = "commit-outcome-unknown"
    title = "Commit outcome unknown"
    status = 504


class AuthenticationFailed(EAIEFError):
    """Uniform API-key authentication refusal."""

    code = "authentication-failed"
    title = "Authentication failed"
    status = 401


class DeliveryFailed(EAIEFError):
    """An event remains pending for retry."""

    code = "delivery-failed"
    title = "Event delivery failed"
    status = 503
