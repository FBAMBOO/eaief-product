"""Bitemporal authoritative identity components and recorded distinct constraints."""

from dataclasses import dataclass, field
from datetime import datetime

from eaief.kernel.refs import Ref
from eaief.model import Validity
from eaief.model.base import Score, Value
from eaief.model.references import EvidenceRef
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import CatalogueData

from .governance import Edge, SubjectKey, entries, visible
from .results import Fact, Resolution, Unknown, ordered
from .witnesses import in_span


class MatchProposal(Value):
    subjects: tuple[str, str]
    confidence: Score
    witnesses: tuple[EvidenceRef, ...]


class Rule(Value):
    source: str


@dataclass
class IdentityGraph:
    neighbours: dict[str, set[str]] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    keys: dict[str, list[SubjectKey]] = field(default_factory=dict)

    @classmethod
    async def load(
        cls,
        unit: SecurityUnit,
        data: CatalogueData,
        at: datetime,
        known: datetime,
        periods: dict[Ref, Validity] | None = None,
    ) -> "IdentityGraph":
        graph = cls()
        source_edges = await entries(data, Edge, "edge", None, known)
        rules = (
            {rule.source for rule in await entries(data, Rule, "identity-rule", None, known)}
            if source_edges
            else set()
        )
        for edge in source_edges:
            if edge.basis == "proposal" or (edge.basis == "source" and edge.source not in rules):
                continue
            if not in_span(
                edge.validity.valid_from, edge.validity.valid_until, at
            ) or not await visible(unit, edge.witness, at, known, periods):
                continue
            graph.edges.append(edge)
            if edge.value == "same":
                left, right = edge.subjects
                graph.neighbours.setdefault(left, set()).add(right)
                graph.neighbours.setdefault(right, set()).add(left)
        for subject in await entries(data, SubjectKey, "entity", None, known):
            if await visible(unit, subject.witness, at, known, periods):
                graph.keys.setdefault(subject.key, []).append(subject)
        return graph

    def component(self, name: str) -> frozenset[str]:
        seen = {name}
        queue = [name]
        while queue:
            for neighbour in self.neighbours.get(queue.pop(), set()) - seen:
                seen.add(neighbour)
                queue.append(neighbour)
        return frozenset(seen)

    def map(
        self, subjects: tuple[str, ...]
    ) -> tuple[tuple[str, ...], tuple[Ref, ...], tuple[str, ...]]:
        names = set()
        witnesses: set[Ref] = set()
        ambiguous: set[str] = set()
        for name in subjects:
            choices = self.keys.get(name, [])
            witnesses.update(item.witness for item in choices)
            groups = (
                {self.component(item.name) for item in choices}
                if choices
                else {self.component(name)}
            )
            if len(groups) > 1:
                ambiguous.update(item.name for item in choices)
            for group in groups:
                names.add(min(group))
                for edge in self.edges:
                    if set(edge.subjects) <= group:
                        witnesses.add(edge.witness)
                        if edge.value == "distinct":
                            ambiguous.update(group)
        return tuple(sorted(names)), ordered(tuple(witnesses)), tuple(sorted(ambiguous))

    def equivalence(self, subjects: tuple[str, ...]) -> Resolution:
        if len(subjects) != 2:
            return Unknown(reason="no_record")
        names, support, ambiguous = self.map(subjects)
        if ambiguous:
            return Unknown(reason="ambiguous_subject", candidates=ambiguous, witnesses=support)
        if len(names) == 1 and support:
            return Fact(value="same", witnesses=support)
        for edge in self.edges:
            if edge.value == "distinct" and {min(self.component(s)) for s in edge.subjects} == set(
                names
            ):
                return Fact(value="distinct", witnesses=ordered((*support, edge.witness)))
        return Unknown(reason="no_record", witnesses=support)
