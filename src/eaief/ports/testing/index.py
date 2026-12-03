"""Backend-independent, byte-for-byte Index observations for a supplied disposable store."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import IndexHit, SearchQuery
from eaief.ports import Index


@dataclass(frozen=True)
class IndexCase:
    """An oracle for a query against the readable-only projection, in expected rank order."""

    query: SearchQuery
    expected: tuple[tuple[Ref, str], ...]


def observation(query: SearchQuery, hits: tuple[IndexHit, ...]) -> bytes:
    """Encode every delivered field, order, returned count and remaining result slots."""
    return canonical_json(
        {
            "hits": [hit.model_dump(mode="json") for hit in hits],
            "returned": len(hits),
            "shortfall": query.limit - len(hits),
        }
    )


async def check_noninterference(
    adapter: Index,
    context: RequestContext,
    cases: tuple[IndexCase, ...],
    add_hidden: Callable[[], Awaitable[None]],
) -> None:
    """Repeat identical queries after adding excluded entries. Fail even on score-only drift."""
    if not any(case.expected for case in cases) or not any(not case.expected for case in cases):
        raise InvalidValue("Supply both a supported match and a no-hit control.")
    before = []
    for case in cases:
        hits = await adapter.query(context, case.query)
        if tuple((hit.revision_ref, hit.locator) for hit in hits) != case.expected:
            raise InvalidValue("Incorrect readable-only hit identities or order.")
        before.append(observation(case.query, hits))
    await add_hidden()
    for case, original in zip(cases, before, strict=True):
        after = observation(case.query, await adapter.query(context, case.query))
        if after != original:
            raise InvalidValue("Excluded entries changed the delivered index observation.")
