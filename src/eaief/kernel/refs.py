"""Immutable references to one revision of a tenant-owned object."""

from dataclasses import dataclass

from .errors import InvalidValue
from .ids import parse_id

# These are the reference kinds in the historical v2 Ref contract.
REF_KINDS = frozenset(
    """information evidence relation artifact source task requirement_profile gap gate context
    plan policy_decision approval execution receipt validation knowledge capability feedback event
    conflict handoff model_observation type_registration operation other_registered certificate
    approval_request retrieval_plan adapter specification waiver""".split()
)


@dataclass(frozen=True, slots=True)
class Ref:
    """Identify a tenant, kind, prefixed identifier and positive immutable revision."""

    kind: str
    id: str
    revision: int
    tenant: str

    def __post_init__(self) -> None:
        if (
            self.kind not in REF_KINDS
            or not isinstance(self.tenant, str)
            or not self.tenant.strip()
        ):
            raise InvalidValue("A reference needs a registered kind and a tenant.")
        if type(self.revision) is not int or self.revision < 1:
            raise InvalidValue("A reference revision must be a positive integer.")
        prefix = {"task": "tsk", "source": "src", "context": "ctx"}.get(self.kind)
        parse_id(self.id, expected_prefix=prefix)
