"""Reciprocal-rank fusion within a single readable snapshot."""

from collections import defaultdict
from typing import Literal

from eaief.kernel.errors import InvalidValue
from eaief.model import IndexHit
from eaief.ports.ranking import with_fields

FusionTie = Literal["lexical-first", "vector-first", "identifier"]
DEFAULT_FUSION_TIE: FusionTie = "lexical-first"


def fuse(
    lexical: tuple[IndexHit, ...],
    vector: tuple[IndexHit, ...],
    constant: int,
    limit: int,
    tie_rule: FusionTie = DEFAULT_FUSION_TIE,
) -> tuple[IndexHit, ...]:
    if type(constant) is not int or constant < 1:
        raise InvalidValue("Choose a positive reciprocal-rank constant.")
    groups: dict[tuple[str, int, str], list[tuple[int, IndexHit]]] = defaultdict(list)
    for ranking in (lexical, vector):
        for rank, hit in enumerate(ranking, 1):
            key = (hit.revision_ref.id, hit.revision_ref.revision, hit.locator or "")
            groups[key].append((rank, hit))
    totals = {key: sum(1 / (constant + n) for n, _ in group) for key, group in groups.items()}
    missing = max(len(lexical), len(vector)) + 1

    def order(key: tuple[str, int, str]) -> tuple[float, int, int, tuple[str, int, str]]:
        first = second = missing
        if tie_rule != "identifier":
            ranks = {hit.method: rank for rank, hit in groups[key]}
            first, second = ranks.get("lexical", missing), ranks.get("vector", missing)
            if tie_rule == "vector-first":
                first, second = second, first
        return -totals[key], first, second, key

    return tuple(
        with_fields(
            groups[key][0][1],
            method="fused",
            score=totals[key],
            method_scores=tuple((h.method, h.score) for _, h in groups[key]),
        )
        for key in sorted(groups, key=order)[:limit]
    )
