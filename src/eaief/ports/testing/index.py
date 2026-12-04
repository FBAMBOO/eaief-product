"""Backend-independent, byte-for-byte Index observations for a supplied disposable store."""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import IndexEntry, IndexHit, Predicate, SearchQuery
from eaief.ports import Index
from eaief.ports.ranking import with_fields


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


async def check_scope_and_rebuild(
    adapter: Index,
    caller: RequestContext,
    other: RequestContext,
    query: SearchQuery,
    replacement: IndexEntry,
) -> None:
    """Verify two seeded tenants, refusal of unsupported filters and retention on failed rebuild."""
    if caller.tenant == other.tenant or replacement.revision_ref.tenant != caller.tenant:
        raise InvalidValue("Supply different tenants and a replacement belonging to the first.")
    initial = await adapter.query(caller, query)
    sibling = await adapter.query(other, query)
    if not initial or not sibling:
        raise InvalidValue("Seed a supported positive match in each tenant.")
    for context, hits in ((caller, initial), (other, sibling)):
        if any(hit.revision_ref.tenant != context.tenant for hit in hits):
            raise InvalidValue("A tenant received a foreign citation.")
    unsupported = with_fields(
        query, filters=(Predicate(field="fixture.unregistered", operator="eq", operand=True),)
    )
    try:
        await adapter.query(caller, unsupported)
    except InvalidValue:
        pass
    else:
        raise InvalidValue("The index accepted an unsupported filter.")

    class Interrupted(Exception):
        pass

    async def entries() -> AsyncIterator[IndexEntry]:
        yield replacement
        raise Interrupted

    try:
        await adapter.rebuild(caller, entries())
    except Interrupted:
        pass
    else:
        raise InvalidValue("A failed input stream completed as a successful rebuild.")
    if (
        await adapter.query(caller, query) != initial
        or await adapter.query(other, query) != sibling
    ):
        raise InvalidValue("The interrupted rebuild changed the published observations.")
