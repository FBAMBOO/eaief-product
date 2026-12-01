"""CloudEvents 1.0 envelopes with event-specific data and exact state-change identities."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import ConfigDict, Discriminator, Field, Tag, field_validator, model_validator

from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import parse_id
from eaief.kernel.refs import Ref

from .base import Instant, Revision, Text, Value
from .state_machines import MACHINES, transition


class StateChange(Value):
    """Record the prior state, destination and reason for one aggregate change."""

    kind: Literal["transition"]
    previous: Text
    current: Text
    reason: Text


class RevisionNotice(Value):
    """Point to the produced revision and its supporting records."""

    kind: Literal["revision"]
    record: Ref
    evidence: tuple[Ref, ...]
    reason: Text


@dataclass(frozen=True, slots=True)
class EventSpec:
    """The aggregate and exact edge or revision notice associated with a wire type."""

    aggregate: str
    previous: str | None = None
    current: str | None = None


def _catalogue() -> Mapping[str, EventSpec]:
    entries = {
        f"eaief.{aggregate}.{previous}_to_{current}.v1": EventSpec(aggregate, previous, current)
        for aggregate, machine in MACHINES.items()
        for previous, destinations in machine.edges.items()
        for current in destinations
    }
    for notice in (
        "task.received",
        "source.discovered",
        "information.validated",
        "conflict.opened",
        "requirement.changed",
        "gap.changed",
        "gate.evaluated",
        "context.projected",
        "context.invalidated",
        "model.invoked",
        "plan.proposed",
        "plan.validated",
        "policy.decided",
        "receipt.observed",
        "validation.completed",
        "budget.changed",
        "handoff.changed",
        "result.released",
        "audit.denied",
    ):
        entries[f"eaief.{notice}.v1"] = EventSpec(notice.split(".")[0])
    return MappingProxyType(entries)


EVENTS = _catalogue()

# Contract subjects are the immutable artefact concerned by a notice, or the changing aggregate.
_SUBJECT_PREFIX = {
    "task": "tsk",
    "source": "src",
    "execution": "exe",
    "knowledge": "knw",
    "approval": "apr",
    "information": "obj",
    "conflict": "cnf",
    "requirement": "rqt",
    "gap": "gap",
    "gate": "suf",
    "context": "ctx",
    "model": "obs",
    "plan": "pln",
    "policy": "pol",
    "receipt": "rcp",
    "validation": "val",
    "budget": "bdg",
    "handoff": "hnd",
    "result": "dlv",
    "audit": "aud",
}


def _data_kind(value: object) -> str | None:
    if isinstance(value, (RevisionNotice, StateChange)):
        return value.kind
    if isinstance(value, dict) and isinstance(value.get("kind"), str):
        return str(value["kind"])
    return None


class Event(Revision):
    """A CloudEvents JSON envelope. Unknown types and mismatched data are refused."""

    prefix = "evt"
    # CloudEvents extension names use lowercase letters and digits.
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)
    created_at: Instant = Field(alias="createdat")
    created_by: Text = Field(alias="createdby")
    specversion: Literal["1.0"] = "1.0"
    datacontenttype: Literal["application/json"] = "application/json"
    source: Text
    subject: Text
    time: Instant
    type: Text
    data: Annotated[
        Annotated[StateChange, Tag("transition")] | Annotated[RevisionNotice, Tag("revision")],
        Discriminator(_data_kind),
    ]

    @field_validator("source")
    @classmethod
    def _source_uri(cls, value: str) -> str:
        # A CloudEvents source is a nonempty URI-reference (relative references are allowed).
        if re.search(r"[^A-Za-z0-9._~:/?#\[\]@!$&\'()*+,;=%-]|%(?![0-9A-Fa-f]{2})", value):
            raise InvalidValue("Event source must be a URI-reference.")
        try:
            urlsplit(value)
        except ValueError:
            raise InvalidValue("Invalid event source URI-reference.") from None
        return value

    @model_validator(mode="after")
    def _event(self) -> Self:
        spec = EVENTS.get(self.type)
        if spec is None:
            raise InvalidValue("Unknown event type.")
        parse_id(self.subject, expected_prefix=_SUBJECT_PREFIX[spec.aggregate])
        if isinstance(self.data, StateChange):
            transition(spec.aggregate, self.data.previous, self.data.current)
            if (self.data.previous, self.data.current) != (spec.previous, spec.current):
                raise InvalidValue("Event data does not match its declared transition.")
        elif spec.previous is not None:
            raise InvalidValue("A transition event requires state-change data.")
        elif self.data.record.id != self.subject or self.data.record.tenant != self.tenant:
            raise InvalidValue("The notice must reference the subject in its tenant.")
        return self
