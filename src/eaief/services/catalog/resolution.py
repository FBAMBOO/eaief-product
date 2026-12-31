"""Governed temporal queries over evidence, identity, decisions and metric definitions."""

import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime

from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import as_utc
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import Relation, Validity
from eaief.model.base import Instant
from eaief.ports import SecurityUnit
from eaief.ports.catalogue_storage import CatalogueData, catalogue_data, catalogue_snapshot
from eaief.services.registry.catalog import tenant_ref

from .administration import Administration
from .conflicts import Decision, Opening, agreement, cohort, comparator
from .governance import RelationMarker, entries, visible
from .matching import IdentityGraph, MatchProposal
from .results import ConflictResult as ConflictResult
from .results import Fact as Fact
from .results import Resolution as Resolution
from .results import Unknown as Unknown
from .results import disclosure, ordered
from .witnesses import Audience, Observation, audience, authorized, in_span, observation


@dataclass
class Answer:
    unit: SecurityUnit
    data: CatalogueData
    view: Audience
    graph: IdentityGraph
    at: datetime
    known: datetime
    cache: dict[Ref, Observation] = field(default_factory=dict)

    async def observe(self, ref: Ref) -> Observation:
        if ref not in self.cache:
            self.cache[ref] = await observation(
                self.unit, self.view, await self.data.witness_hit(ref.id)
            )
        return self.cache[ref]

    async def release(self, result: Resolution, dependencies: tuple[Ref, ...] = ()) -> Resolution:
        refs = ordered((*result.witnesses, *dependencies))
        rows = tuple([await self.observe(ref) for ref in refs])
        denied = disclosure(rows)
        if denied is not None or result.witnesses == refs:
            return denied or result
        return type(result).model_validate_json(
            canonical_json(
                result.model_dump(mode="json") | {"witnesses": [asdict(ref) for ref in refs]}
            )
        )

    async def resolve(self, subject: str | tuple[str, ...], attribute: str) -> Resolution:
        raw = (subject,) if isinstance(subject, str) else subject
        if (
            not isinstance(raw, tuple)
            or not raw
            or not all(isinstance(s, str) and s.strip() for s in raw)
        ):
            raise InvalidValue("A catalogue query requires nonempty subject identifiers.")
        if not isinstance(attribute, str) or not attribute.strip():
            raise InvalidValue("A catalogue query requires a named attribute.")
        terms = tuple(sorted(set(raw)))
        names, identity, ambiguous = self.graph.map(terms)
        if ambiguous:
            return await self.release(
                Unknown(reason="ambiguous_subject", candidates=ambiguous), identity
            )
        if attribute == "equivalence":
            return await self.release(self.graph.equivalence(terms))
        expanded = any(s in self.graph.neighbours or s in self.graph.keys for s in terms)
        hits = await self.data.applicable(
            None if expanded else names, attribute, self.at, self.known
        )
        rows = []
        dependencies = set(identity)
        identity_support: dict[Ref, tuple[Ref, ...]] = {}
        for hit in hits:
            ref = Ref("evidence", hit.identifier, 1, self.view.caller.tenant)
            if ref not in self.cache:
                self.cache[ref] = await observation(self.unit, self.view, hit)
            row = self.cache[ref]
            if row.deleted:
                # As the derivation pass will leave it: no record, rather than a withheld one.
                continue
            if row.evidence.predicate != attribute or (
                not expanded and row.evidence.subjects != names
            ):
                raise StorageIntegrity("A temporal index points to different evidence.")
            found, support, blocked = self.graph.map(row.evidence.subjects)
            if found == names and not blocked:
                rows.append(row)
                identity_support[row.ref] = support
        if not rows:
            return await self.release(Unknown(reason="no_record"), tuple(dependencies))
        eligible = [row for row in rows if authorized(row.evidence)]
        final = [row for row in eligible if row.evidence.is_final]
        explaining = final or eligible or rows
        refs = ordered(tuple(row.ref for row in explaining))
        for ref in refs:
            dependencies.update(identity_support[ref])
        if not final:
            return await self.release(
                Unknown(
                    reason="not_final" if eligible else "no_authoritative_record", witnesses=refs
                ),
                tuple(dependencies),
            )
        rule, definitions = await comparator(
            self.unit, self.data, self.view.caller.tenant, attribute, self.at, self.known
        )
        dependencies.update(definitions)
        same, value = agreement(tuple(row.evidence.conclusion for row in final), rule)
        if same:
            return await self.release(Fact(value=value, witnesses=refs), tuple(dependencies))
        key = cohort(refs)
        decisions = await entries(self.data, Decision, "conflict-decision", key, self.known)
        for dec in reversed(decisions):
            if in_span(dec.validity.valid_from, dec.validity.valid_until, self.at):
                winning = next(row for row in final if row.ref == dec.prevailing)
                return await self.release(
                    Fact(value=json.loads(winning.evidence.conclusion), witnesses=refs),
                    tuple(dependencies),
                )
        opened = await entries(self.data, Opening, "conflict", key, self.known)
        result = ConflictResult(witnesses=refs, conflict=opened[-1].conflict if opened else None)
        return await self.release(result, tuple(dependencies))


@dataclass
class Snapshot:
    unit: SecurityUnit
    data: CatalogueData
    view: Audience
    latest: datetime
    answers: dict[tuple[datetime, datetime], Answer] = field(default_factory=dict)
    standing: dict[Ref, Observation] = field(default_factory=dict)
    periods: dict[Ref, Validity] = field(default_factory=dict)

    async def at(self, as_of: Instant, known_at: Instant) -> Answer:
        if not isinstance(as_of, datetime) or not isinstance(known_at, datetime):
            raise InvalidValue("A catalogue query requires two explicit instants.")
        at, known = as_utc(as_of), as_utc(known_at)
        if known > self.latest:
            raise InvalidValue("Knowledge time cannot be later than the clock.")
        key = (at, known)
        if key not in self.answers:
            graph = await IdentityGraph.load(self.unit, self.data, at, known, self.periods)
            self.answers[key] = Answer(
                self.unit, self.data, self.view, graph, at, known, self.standing
            )
        return self.answers[key]


async def directed_candidates(
    answer: Answer, subject: str, predicate: str
) -> tuple[tuple[Ref, ...], tuple[str, ...], list[tuple[RelationMarker, tuple[Ref, ...]]]]:
    """Return one visible, evidenced edge at a time, retaining its own identity dependencies."""
    names, support, ambiguous = answer.graph.map((subject,))
    links: list[tuple[RelationMarker, tuple[Ref, ...]]] = []
    if not ambiguous:
        active = {e.relation for e in answer.graph.edges}
        for marker in await entries(answer.data, RelationMarker, "relation", None, answer.known):
            if marker.predicate != predicate or not in_span(
                marker.validity.valid_from, marker.validity.valid_until, answer.at
            ):
                continue
            origins, ids, blocked = answer.graph.map((marker.subjects[0],))
            if (
                origins != names
                or blocked
                or (predicate == "equivalence" and marker.relation not in active)
            ):
                continue
            if await visible(answer.unit, marker.witness, answer.at, answer.known):
                links.append((marker, ordered((*support, *ids, marker.witness))))
    return support, ambiguous, links


async def directed_relations(answer: Answer, subject: str, predicate: str) -> Resolution:
    """Resolve evidenced, directed relations within an already governed snapshot."""
    support, ambiguous, links = await directed_candidates(answer, subject, predicate)
    if ambiguous:
        return await answer.release(
            Unknown(reason="ambiguous_subject", candidates=ambiguous), support
        )
    if not links:
        return await answer.release(Unknown(reason="no_record"), support)
    refs = ordered(tuple(r for _, witnesses in links for r in witnesses))
    return await answer.release(
        Fact(
            value=[asdict(ref) for ref in ordered(tuple(m.relation for m, _ in links))],
            witnesses=refs,
        )
    )


class Catalogue(Administration):
    @asynccontextmanager
    async def _snapshot(self, ctx: RequestContext) -> AsyncIterator[Snapshot]:
        async with AsyncExitStack() as stack:
            # A second writer may arrive between the committed policy audit and this snapshot.
            async with self.policy.operation_deadline(
                "authorization", request_id=ctx.request_id
            ) as phases:
                decision = await self.policy.enforce(
                    ctx, "catalogue.resolve", tenant_ref(ctx.tenant)
                )
                phases.enter("snapshot")
                unit = await stack.enter_async_context(catalogue_snapshot(self.policy.store, ctx))
                phases.enter("authority")
                view = await audience(unit, ctx, decision.policy_epoch)
                data = await catalogue_data(unit)
                latest = min(self.policy.clock.now(), decision.created_at)
            yield Snapshot(unit, data, view, latest)

    @asynccontextmanager
    async def _answer(
        self, ctx: RequestContext, as_of: Instant, known_at: Instant
    ) -> AsyncIterator[Answer]:
        async with self._snapshot(ctx) as snapshot:
            yield await snapshot.at(as_of, known_at)

    async def resolve_history(
        self,
        ctx: RequestContext,
        queries: tuple[tuple[str | tuple[str, ...], str, Instant, Instant], ...],
    ) -> tuple[Resolution, ...]:
        """Resolve explicit temporal queries in one governed snapshot, preserving their input order."""
        async with self._snapshot(ctx) as snapshot:
            if not 1 <= len(queries) <= 1024:
                raise InvalidValue(
                    "A catalogue history query requires between one and 1024 claims."
                )
            results = []
            for subject, attribute, as_of, known_at in queries:
                answer = await snapshot.at(as_of, known_at)
                results.append(await answer.resolve(subject, attribute))
            return tuple(results)

    async def resolve(
        self,
        ctx: RequestContext,
        subject: str | tuple[str, ...],
        attribute: str,
        as_of: Instant,
        known_at: Instant,
    ) -> Resolution:
        async with self._answer(ctx, as_of, known_at) as answer:
            return await answer.resolve(subject, attribute)

    async def resolve_many(
        self,
        ctx: RequestContext,
        claims: tuple[tuple[str | tuple[str, ...], str], ...],
        as_of: Instant,
        known_at: Instant,
    ) -> tuple[Resolution, ...]:
        """Answer a bounded list at the same coordinates under one permit and storage snapshot."""
        async with self._answer(ctx, as_of, known_at) as answer:
            if not 1 <= len(claims) <= 1024:
                raise InvalidValue("A catalogue query batch requires between one and 1024 claims.")
            return tuple(
                [await answer.resolve(subject, predicate) for subject, predicate in claims]
            )

    async def suggest_matches(
        self, ctx: RequestContext, subject: str, as_of: Instant, known_at: Instant
    ) -> tuple[MatchProposal, ...] | Unknown:
        """Suggest unconfirmed pairs from the local keys and display names of evidenced entities."""
        async with self._answer(ctx, as_of, known_at) as answer:
            names, support, ambiguous = answer.graph.map((subject,))
            if ambiguous:
                result = await answer.release(
                    Unknown(reason="ambiguous_subject", candidates=ambiguous), support
                )
                assert isinstance(result, Unknown)
                return result
            descriptions: dict[str, list[tuple[str, str, Ref]]] = {}
            for keys in answer.graph.keys.values():
                for key in keys:
                    row = await answer.observe(key.witness)
                    value = json.loads(row.evidence.conclusion)
                    descriptions.setdefault(key.name, []).append(
                        (key.key, value["display_name"], key.witness)
                    )
            originals = [
                x
                for name, items in descriptions.items()
                if min(answer.graph.component(name)) in names
                for x in items
            ]
            if not originals:
                return Unknown(reason="no_record")
            dependencies = {*support, *(item[2] for item in originals)}
            proposals = []
            for other, items in sorted(descriptions.items()):
                if other == subject:
                    continue
                confidence = 0.0
                witnesses: set[Ref] = set()
                for k1, n1, w1 in originals:
                    for k2, n2, w2 in items:
                        score = (int(k1 == k2) + int(n1 == n2)) / 2
                        if score:
                            confidence = max(confidence, score)
                            witnesses.update((w1, w2))
                if confidence:
                    existing = answer.graph.equivalence(tuple(sorted((subject, other))))
                    dependencies.update((*witnesses, *existing.witnesses))
                    if isinstance(existing, Fact) or (
                        isinstance(existing, Unknown) and existing.reason == "ambiguous_subject"
                    ):
                        continue
                    proposals.append(
                        MatchProposal(
                            subjects=(subject, other),
                            confidence=confidence,
                            witnesses=ordered(tuple(witnesses)),
                        )
                    )
            unavailable = disclosure(
                tuple([await answer.observe(ref) for ref in ordered(tuple(dependencies))])
            )
            return unavailable if unavailable else tuple(proposals)

    async def relations(
        self, ctx: RequestContext, subject: str, predicate: str, as_of: Instant, known_at: Instant
    ) -> Resolution:
        """Find the directed, evidenced relations from the subject at both instants."""
        async with self._answer(ctx, as_of, known_at) as answer:
            return await directed_relations(answer, subject, predicate)

    async def read_relation(
        self, ctx: RequestContext, ref: Ref, as_of: Instant, known_at: Instant
    ) -> Resolution:
        async with self._answer(ctx, as_of, known_at) as answer:
            record = await (await answer.unit.repository(Relation)).get(ref)
            span = record.validity
            if (
                span is None
                or span.recorded_at > answer.known
                or not in_span(span.valid_from, span.valid_until, answer.at)
            ):
                return Unknown(reason="no_record")
            for witness in record.evidence:
                if not await visible(answer.unit, witness, answer.at, answer.known):
                    return Unknown(reason="no_record")
            if record.predicate == "equivalence" and all(
                edge.relation != ref for edge in answer.graph.edges
            ):
                return Unknown(reason="no_authoritative_record")
            return await answer.release(
                Fact(value=record.model_dump(mode="json"), witnesses=record.evidence)
            )

    async def metric(
        self, ctx: RequestContext, subject: str, name: str, as_of: Instant, known_at: Instant
    ) -> Resolution:
        """Sum the named numeric terms of the governed definition in force at both instants."""
        async with self._answer(ctx, as_of, known_at) as answer:
            definition = await answer.resolve(name, "definition")
            if not isinstance(definition, Fact):
                return definition
            spec = definition.value
            terms = spec.get("terms") if isinstance(spec, dict) else None
            if not isinstance(terms, list):
                raise StorageIntegrity("The metric definition does not contain a closed term list.")
            witnesses = list(definition.witnesses)
            total: int | float = 0
            for term in terms:
                if not isinstance(term, str):
                    raise StorageIntegrity("Metric terms must name attributes.")
                part = await answer.resolve(subject, term)
                if not isinstance(part, Fact):
                    return await answer.release(part, tuple(witnesses))
                number = part.value
                if isinstance(number, bool) or not isinstance(number, (int, float)):
                    return Unknown(
                        reason="not_final", witnesses=ordered((*witnesses, *part.witnesses))
                    )
                total += number
                witnesses.extend(part.witnesses)
            return Fact(value=total, witnesses=ordered(tuple(witnesses)))
