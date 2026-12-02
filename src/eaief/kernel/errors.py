"""Stable error codes and RFC 9457 problem documents."""

from typing import ClassVar, NotRequired, TypedDict


class ProblemDetails(TypedDict):
    """JSON representation of a product error, optionally tied to an occurrence."""

    type: str
    title: str
    status: int
    detail: str
    instance: NotRequired[str]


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
