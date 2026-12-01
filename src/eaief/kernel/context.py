"""Explicit, immutable identity and control information for a service request."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from types import MappingProxyType
from typing import TypeAlias

from .errors import InvalidValue

Attribute: TypeAlias = (
    bool | int | float | str | Mapping[str, "Attribute"] | Sequence["Attribute"] | None
)


class ControlMode(StrEnum):
    """Control modes shared by service callers and configuration."""

    AGENT_AUTONOMOUS = "agent_autonomous"
    HYBRID = "hybrid"
    EAIEF_CONTROLLED = "eaief_controlled"


def _freeze(value: Attribute) -> Attribute:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float) and isfinite(value):
        return value
    if isinstance(value, Mapping):
        return _freeze_attributes(value)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    raise InvalidValue("A request attribute must be a finite JSON value.")


def _freeze_attributes(attributes: Mapping[str, Attribute]) -> Mapping[str, Attribute]:
    if not all(isinstance(key, str) for key in attributes):
        raise InvalidValue("Request attribute keys must be strings.")
    return MappingProxyType({key: _freeze(item) for key, item in attributes.items()})


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Snapshot caller identity and JSON policy attributes, rejecting incomplete context."""

    tenant: str
    principal: str
    roles: frozenset[str]
    attributes: Mapping[str, Attribute]
    purpose: str
    request_id: str
    trace_id: str
    control_mode: ControlMode

    def __post_init__(self) -> None:
        labels = (self.tenant, self.principal, self.purpose, self.request_id, self.trace_id)
        if not all(isinstance(label, str) and label.strip() for label in labels):
            raise InvalidValue("Identity, purpose, request and trace identifiers are required.")
        if isinstance(self.roles, str) or not all(
            isinstance(role, str) and role.strip() for role in self.roles
        ):
            raise InvalidValue("Roles must be a collection of nonempty names.")
        try:
            mode = ControlMode(self.control_mode)
        except ValueError:
            raise InvalidValue("Unknown control mode.") from None
        object.__setattr__(self, "control_mode", mode)
        object.__setattr__(self, "roles", frozenset(self.roles))
        if not isinstance(self.attributes, Mapping):
            raise InvalidValue("Request attributes must be a JSON object.")
        try:
            attributes = _freeze_attributes(self.attributes)
        except RecursionError:
            raise InvalidValue("Request attributes must be finite, acyclic JSON.") from None
        object.__setattr__(self, "attributes", attributes)
