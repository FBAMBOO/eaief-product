"""Search named connectors and verify eligible object locators before acquiring the plan writer."""

from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from time import monotonic
from typing import Literal

import anyio

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, MissingRecord, PolicyDenied, SnapshotConflict
from eaief.kernel.refs import Ref
from eaief.kernel.source_errors import SourceRefused
from eaief.model import (
    InformationObject,
    JsonObject,
    PolicyDecision,
    PolicyRequest,
    RetrievalPlan,
    SearchQuery,
)
from eaief.model.object_access import Audience
from eaief.ports import SecurityUnit, SourceConnector, transaction
from eaief.ports.index_storage import index_data, query_budget, retrieval_snapshot
from eaief.ports.ranking import embedding_space, with_fields
from eaief.ports.source_storage import source_data
from eaief.services.catalog.witnesses import audience
from eaief.services.policy.enforcement import authority
from eaief.services.sources import Sources
from eaief.services.sources.objects import object_head

from . import GovernedIndex
from .citations import current_object
from .structured import CatalogueQuery, structured_results


@dataclass
class SourceRead:
    inaccessible: bool = False
    unavailable: bool = False
    prepared: bool = False
    live_unavailable: bool = False
    bound: bool = False
    verified: tuple[Ref, ...] | None = None
    captured: list[tuple[Ref, str]] = field(default_factory=list)


class ExternalSources:
    def __init__(
        self,
        sources: Sources,
        index: GovernedIndex,
        ctx: RequestContext,
        plan: RetrievalPlan,
        deadline: float,
        recorded: Mapping[Ref, tuple[tuple[Ref, str], ...]] | None = None,
    ):
        self.sources = sources
        self.index = index
        self.ctx = ctx
        self.plan = plan
        self.deadline = deadline
        self.recorded = recorded
        self.reads: dict[Ref, SourceRead] = {}
        self.attempts = 0
        self.exclusions: Counter[str] = Counter()

    async def prepare(self, decision: PolicyDecision) -> None:
        """Discard prepared data if the ordinary writer requests a new authority evaluation."""
        self.reads.clear()
        sources = tuple(self.recorded) if self.recorded is not None else self.plan.sources
        for n, source in enumerate(sources):
            read = SourceRead()
            self.reads[source] = read
            share = max(0.0, self.deadline - monotonic()) / (len(sources) - n)
            try:
                with anyio.fail_after(share):
                    await self.prepare_source(source, read, decision, monotonic() + share)
            except (PolicyDenied, MissingRecord):
                read.inaccessible = True
            except Exception as error:
                if isinstance(error, SnapshotConflict) and self.recorded is None:
                    # New plans share one retry budget. Stored citations keep their refusal semantics.
                    raise
                if read.prepared:
                    read.captured.clear()
                    read.live_unavailable = True
                    self.exclusions["live unavailable"] += 1
                else:
                    read.unavailable = True
                    self.exclusions["source unavailable"] += 1

    async def prepare_source(
        self, source: Ref, read: SourceRead, decision: PolicyDecision, deadline: float
    ) -> None:
        policy = self.index.policy
        p = self.plan
        async with retrieval_snapshot(policy.store, self.ctx) as unit:
            view = await audience(unit, self.ctx, decision.policy_epoch)
            snapshot = await authority(unit, self.ctx)
            state = await unit.security()
            document = await state.bundle(decision.policy_epoch)
            source_state = await (await source_data(unit)).get(
                "source_settings", source.id, "current"
            )
            fields = source_state.unpack() if source_state else {}
            if fields.get("revision") != source.revision or fields.get("state") not in (
                "active",
                "degraded",
            ):
                raise MissingRecord("Named source unavailable.")
            record = await self.sources._read(unit, source)
        stop = anyio.current_time() + max(0.0, deadline - monotonic())
        sub = await policy._evaluate(
            self.ctx,
            PolicyRequest(action="source.read", resource=source, attributes=JsonObject({})),
            snapshot,
            document,
            True,
            frozenset({"verify_acl"}),
            stop,
            policy.ids.new("pol"),
        )
        if sub.decision.effect == "deny":
            raise PolicyDenied()
        operations = record.source.capabilities.operations
        verify = "verify_acl" in operations and "verify_acl" in (
            *decision.obligations,
            *sub.decision.obligations,
        )
        live = self.recorded is None and "live" in p.methods
        if live and "search" not in operations:
            read.live_unavailable = True
            if not verify:
                return
        if not live and not verify:
            return
        async with self.sources._connector(view.caller, record) as adapter:
            verified: dict[str, bool] = {}
            if verify:
                if self.recorded is not None:
                    candidates = self.recorded[source]
                else:
                    candidates = await self.candidates(source, view, decision, deadline)
                accepted = []
                for ref, locator in candidates:
                    if await self.verify(adapter, view.caller, locator, verified, read, deadline):
                        accepted.append(ref)
                read.verified = tuple(accepted)
            read.prepared = True
            if live and "search" in operations:
                try:
                    await self.search(
                        adapter, view.caller, source, decision, read, verify, verified, deadline
                    )
                except Exception:
                    read.captured.clear()
                    read.live_unavailable = True
                    self.exclusions["live unavailable"] += 1

    async def candidates(
        self, source: Ref, view: Audience, decision: PolicyDecision, deadline: float
    ) -> tuple[tuple[Ref, str], ...]:
        p = self.plan
        limit = p.verification_limit - self.attempts + 1
        selected: dict[Ref, str] = {}

        async def collect(obj: InformationObject) -> bool:
            if obj.provenance.source == source and len(selected) < limit:
                selected[Ref("information", obj.id, obj.revision, obj.tenant)] = (
                    obj.provenance.locator
                )
            return True

        async with retrieval_snapshot(self.index.policy.store, self.ctx) as unit:
            fresh = await audience(unit, self.ctx, decision.policy_epoch)
            if "lexical" in p.methods or "vector" in p.methods:
                method: Literal["lexical", "vector", "fused"] = (
                    "fused"
                    if "vector" in p.methods and "lexical" in p.methods
                    else "vector"
                    if "vector" in p.methods
                    else "lexical"
                )
                query = SearchQuery(
                    text=p.query,
                    as_of=p.as_of,
                    filters=p.filters,
                    history=p.history,
                    sources=(source,),
                    limit=p.limit,
                    method=method,
                )
                if method in ("fused", "vector"):
                    if self.index.embedder is None:
                        raise ConfigurationError("Vector method unavailable.")
                    name, dimension = embedding_space(
                        await self.index.embedder.describe(view.caller)
                    )
                    query = with_fields(query, embedder=name, dimension=dimension)
                data = await index_data(unit)
                with query_budget(deadline):
                    selected.update(await data.candidates(fresh, query, limit))
            if p.catalogue_query is not None:
                spec = CatalogueQuery.model_validate_json(
                    canonical_json(p.catalogue_query.unpack())
                )
                for group in p.methods:
                    if group in ("catalogue", "relation"):
                        await structured_results(
                            unit,
                            fresh,
                            p,
                            spec,
                            decision.created_at,
                            deadline,
                            group,
                            limit * len(p.sources),
                            collect,
                            limit,
                        )
        return tuple(selected.items())

    async def refresh(self, unit: SecurityUnit, sources: Collection[Ref] | None = None) -> None:
        data = await source_data(unit)
        for source in self.reads if sources is None else sources:
            read = self.reads[source]
            value = await data.get("source_settings", source.id, "current")
            state = value.unpack() if value is not None else {}
            if state.get("revision") != source.revision or state.get("state") not in (
                "active",
                "degraded",
            ):
                read.inaccessible = True

    async def admits(self, obj: InformationObject) -> bool:
        read = self.reads.get(obj.provenance.source)
        return bool(
            read
            and not read.inaccessible
            and not read.unavailable
            and (
                read.verified is None
                or Ref("information", obj.id, obj.revision, obj.tenant) in read.verified
            )
        )

    async def verify(
        self,
        adapter: SourceConnector,
        caller: RequestContext,
        locator: str,
        known: dict[str, bool],
        read: SourceRead,
        deadline: float,
    ) -> bool:
        if locator not in known:
            if self.attempts >= self.plan.verification_limit:
                read.bound = True
                return False
            self.attempts += 1
            try:
                share = max(0.0, deadline - monotonic()) / (
                    2 + self.plan.verification_limit - self.attempts
                )
                with anyio.fail_after(share):
                    known[locator] = await adapter.verify_acl(caller, locator) is True
            except TimeoutError:
                known[locator] = False
                self.exclusions["verification timeout"] += 1
            except Exception:
                known[locator] = False
                self.exclusions["verification error"] += 1
            else:
                if not known[locator]:
                    self.exclusions["verification refused"] += 1
        return known[locator]

    async def search(
        self,
        adapter: SourceConnector,
        caller: RequestContext,
        source: Ref,
        decision: PolicyDecision,
        read: SourceRead,
        verify: bool,
        verified: dict[str, bool],
        deadline: float,
    ) -> None:
        p = self.plan
        assert p.as_of is not None
        archive = self.sources.archive
        latest = await archive.load(caller, source, "latest")
        payload = latest.unpack().get("snapshot") if latest is not None else None
        sid = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(sid, str):
            raise MissingRecord("Live source has no captured snapshot.")
        snap = Ref("other_registered", sid, 1, source.tenant)
        limit = min(p.per_source_limit, p.limit)
        # The search port has no offset. The pinned manifest bounds the number of distinct
        # candidates. Apply the delivery limit only after checking current object standing.
        size = 0
        after = ""
        while True:
            page = await archive.page(caller, source, snap, "source_entries", after, 256)
            size += len(page)
            if len(page) < 256:
                break
            after = max(page)
        query = SearchQuery(text=p.query, limit=max(1, size), as_of=p.as_of, history=p.history)
        records = (await adapter.search(caller, snap, query)).records
        for candidate in records:
            try:
                self.sources._check_record(candidate, snap, source)
                original = await archive.entry(caller, source, snap, candidate.locator)
                self.sources.check_manifest_record(candidate, original, source)
            except (SourceRefused, MissingRecord):
                self.exclusions["invalid live record"] += 1
                continue
            if original.refusal is not None:
                self.exclusions["source refusal"] += 1
                continue
            async with transaction(self.index.policy.store, caller, False) as unit:
                view = await audience(unit, caller, decision.policy_epoch)
                head = await object_head(await source_data(unit), source, candidate.locator)
                if head is None or head.address != original.content_digest:
                    continue
                try:
                    await current_object(unit, view, head.object_ref, (source,), p.history, p.as_of)
                except MissingRecord:
                    continue
            if not verify or await self.verify(
                adapter, caller, candidate.locator, verified, read, deadline
            ):
                read.captured.append((head.object_ref, candidate.locator))
            if len(read.captured) == limit:
                break
