"""The catalogue and retrieval share one object-read predicate and classification lattice."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, Self, TypeVar

from eaief.kernel.context import RequestContext

from .information import InformationObject
from .policy import Lattice


class _Condition(Protocol):
    def __and__(self, other: Self, /) -> Self: ...
    def __or__(self, other: Self, /) -> Self: ...


Condition = TypeVar("Condition", bound=_Condition)


@dataclass(frozen=True)
class Audience:
    """Evaluate the same rule on a domain object or on columns in a query snapshot."""

    caller: RequestContext
    lattice: Lattice

    def permits(
        self,
        tenant_is: Callable[[str], Condition],
        classification_in: Callable[[frozenset[str]], Condition],
        empty_acl: Condition,
        acl_overlaps: Callable[[frozenset[str]], Condition],
    ) -> Condition:
        """An object must belong to the tenant, be within clearance and admit the caller."""
        clearance = self.caller.attributes.get("clearance", "public")
        levels = (
            self.lattice.lower.get(clearance, frozenset())
            if isinstance(clearance, str)
            else frozenset()
        )
        readers = self.caller.roles | {self.caller.principal}
        return (
            tenant_is(self.caller.tenant)
            & classification_in(levels)
            & (empty_acl | acl_overlaps(readers))
        )


def readable(view: Audience, obj: InformationObject) -> bool:
    """Apply the object-read rule to a concrete revision."""
    return view.permits(
        lambda tenant: obj.tenant == tenant,
        lambda levels: obj.classification in levels,
        not obj.acl,
        lambda readers: not readers.isdisjoint(obj.acl),
    )
