"""Portable policy language, finite classification order and decision construction."""

from collections.abc import Mapping
from functools import cached_property
from threading import Lock
from typing import Annotated, Literal, Self
from weakref import WeakValueDictionary

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.clock import Clock
from eaief.kernel.context import Attribute, RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref

from .base import JsonObject
from .governance import PolicyDecision
from .port_types import PolicyRequest

MAX_BUNDLE_BYTES = 65536

Name = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9_.-]{0,95}$")]
Effect = Literal["permit", "deny", "permit_with_obligations"]
ActionPattern = Annotated[
    str, StringConstraints(pattern=r"^(\*|[a-zA-Z][a-zA-Z0-9_.-]{0,95}(\.\*)?)$")
]


class _Syntax(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


AttributePath = Annotated[
    str,
    StringConstraints(
        pattern=r"^(principal\.(roles|id|attributes\.[a-zA-Z][\w-]*)|resource\.(id|kind|attributes\.[a-zA-Z][\w-]*)|context\.(purpose|control_mode))$",
        max_length=128,
    ),
]


class Comparison(_Syntax):
    """A typed comparison on a documented request namespace."""

    attribute: AttributePath
    op: Literal["equals", "contains"]


class Condition(Comparison):
    """Compare with a string literal."""

    value: Annotated[str, StringConstraints(max_length=256)]


class AttributeCondition(Comparison):
    """Compare with the string value of another request attribute."""

    value_attribute: AttributePath


class Rule(_Syntax):
    """An action and resource selector with a conjunction of typed conditions."""

    id: Name
    effect: Literal["permit", "forbid"]
    action: ActionPattern = Field(
        description=(
            "An exact action, namespace prefix ending in .* or bare *. Forbid wildcards include "
            "administrative actions. A permit for an administrative action must start with admin."
        )
    )
    kind: str = "*"
    when: Annotated[list[Condition | AttributeCondition], Field(max_length=16)] = Field(
        default_factory=list
    )
    obligations: Annotated[list[Name], Field(max_length=16)] = Field(default_factory=list)

    def applies(self, request: PolicyRequest) -> bool:
        """Match only the selector, before evaluating any attributes."""
        if self.kind not in ("*", request.resource.kind):
            return False
        if (
            self.effect == "permit"
            and request.action.startswith("admin.")
            and not self.action.startswith("admin.")
        ):
            return False
        return self.action in ("*", request.action) or (
            self.action.endswith(".*") and request.action.startswith(self.action[:-1])
        )


class Lattice(_Syntax):
    """A finite partial order. Each level lists its immediate lower levels."""

    default: Name
    levels: Annotated[dict[Name, list[Name]], Field(min_length=1, max_length=64)]

    @cached_property
    def lower(self) -> dict[str, frozenset[str]]:
        result: dict[str, frozenset[str]] = {}

        def visit(name: str, ancestors: frozenset[str]) -> frozenset[str]:
            if name in ancestors or name not in self.levels:
                raise ValueError("Unbound or cyclic classification.")
            if name not in result:
                values = {name}
                for child in self.levels[name]:
                    values.update(visit(child, ancestors | {name}))
                result[name] = frozenset(values)
            return result[name]

        for name in self.levels:
            visit(name, frozenset())
        return result

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.default not in self.lower:
            raise ValueError("Unknown default classification.")
        return self


class Bundle(_Syntax):
    """Validated, bounded policy data shared by the portable engine adapters."""

    rules: Annotated[list[Rule], Field(max_length=128)]
    lattice: Lattice
    destinations: Annotated[dict[str, Name], Field(max_length=128)]

    @model_validator(mode="after")
    def _names(self) -> Self:
        from eaief.kernel.ids import parse_id
        from eaief.kernel.refs import REF_KINDS

        if len({r.id for r in self.rules}) != len(self.rules):
            raise ValueError("Repeated rule identifier.")
        for rule in self.rules:
            if rule.kind != "*" and rule.kind not in REF_KINDS:
                raise ValueError("Unknown resource kind.")
            if rule.effect == "forbid" and rule.obligations:
                raise ValueError("Forbid rules cannot impose obligations.")
        for destination, ceiling in self.destinations.items():
            parse_id(destination, expected_prefix="dst")
            if ceiling not in self.lattice.levels:
                raise ValueError("Unknown destination ceiling.")
        return self

    @classmethod
    def read(cls, document: JsonObject) -> Self:
        """Reject unknown fields, invalid selectors or an inconsistent partial order."""
        try:
            data = document.unpack()
            if len(canonical_json(data)) > MAX_BUNDLE_BYTES:
                raise InvalidValue("Policy bundle exceeds the size limit.")
            return cls.model_validate(data)
        except (ValidationError, ValueError):
            raise InvalidValue("Invalid policy bundle.") from None

    def destination_allows(self, request: PolicyRequest) -> bool:
        """Compare the request's classification to the ceiling on its destination reference."""
        level = request.attributes.unpack().get("classification", self.lattice.default)
        ceiling = self.destinations.get(request.resource.id)
        return (
            request.resource.kind == "other_registered"
            and ceiling is not None
            and isinstance(level, str)
            and level in self.lattice.lower[ceiling]
        )


_syntax: WeakValueDictionary[JsonObject, Bundle] = WeakValueDictionary()
_syntax_lock = Lock()


def compiled_bundle(document: JsonObject) -> Bundle:
    """Share canonical syntax while a loaded revision still owns it."""
    with _syntax_lock:
        parsed = _syntax.get(document)
        if parsed is None:
            parsed = Bundle.read(document)
            _syntax[document] = parsed
        return parsed


# This immutable, storable empty policy identifies decisions made before first activation.
INACTIVE = JsonObject(
    {
        "rules": [],
        "lattice": {"default": "unclassified", "levels": {"unclassified": []}},
        "destinations": {},
    }
)


def attribute(context: RequestContext, request: PolicyRequest, name: str) -> Attribute:
    """Read a documented namespace from JSON or the explicit identity snapshot."""
    fields: Mapping[str, Attribute] = {
        "principal": {
            "id": context.principal,
            "roles": sorted(context.roles),
            "attributes": context.attributes,
        },
        "resource": {
            "id": request.resource.id,
            "kind": request.resource.kind,
            "attributes": request.attributes.unpack(),
        },
        "context": {"purpose": context.purpose, "control_mode": str(context.control_mode)},
    }
    value: Attribute = fields
    for part in name.split("."):
        if not isinstance(value, Mapping) or part not in value:
            raise InvalidValue(f"Missing attribute {name}.")
        value = value[part]
    return value


def policy_decision(
    clock: Clock,
    ids: IdGenerator,
    ctx: RequestContext,
    request: PolicyRequest,
    epoch: str,
    effect: Effect,
    rules: tuple[str, ...] = (),
    obligations: tuple[str, ...] = (),
    identifier: str | None = None,
) -> PolicyDecision:
    """Build a validated decision with a portable audit reference and optional evidence."""
    return PolicyDecision(
        id=identifier or ids.new("pol"),
        tenant=ctx.tenant,
        revision=1,
        created_by=ctx.principal,
        created_at=clock.now(),
        principal=ctx.principal,
        action=request.action,
        resource=request.resource,
        effect=effect,
        rules=rules,
        policy_epoch=epoch,
        obligations=obligations,
    )


def reference(decision: PolicyDecision) -> Ref:
    """Address one immutable decision in the WP-03 revision repository."""
    return Ref("policy_decision", decision.id, decision.revision, decision.tenant)


def epoch(document: JsonObject) -> str:
    """Address a bundle by its canonical JSON content, independent of YAML presentation."""
    return digest(document.unpack())
