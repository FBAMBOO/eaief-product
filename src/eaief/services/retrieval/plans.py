"""Disclose a previously recorded index citation under current authority."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, MissingRecord
from eaief.kernel.refs import Ref
from eaief.model import (
    InformationObject,
    PolicyDecision,
    RetrievalPlan,
    RetrievalResult,
)
from eaief.model.base import Instant
from eaief.model.information import LifecycleStatus
from eaief.model.object_access import Audience, readable
from eaief.ports import SecurityUnit, transaction
from eaief.ports.source_storage import source_data
from eaief.services.catalog.witnesses import audience
from eaief.services.sources.objects import object_head

if TYPE_CHECKING:
    from . import GovernedIndex

Standing = Literal["superseded", "revoked", "expired"]


@dataclass(frozen=True)
class StoredCitation:
    """A permitted recorded citation. Historical ranking aggregates are private to the execution."""

    result: Ref
    plan: Ref
    source: Ref
    access_decision: Ref
    object_ref: Ref | None
    locator: str | None
    outcome: str
    method: str | None
    standing: tuple[Standing, ...]


class Retrieval:
    """Read a stored index citation under the current reader's policy and object standing."""

    def __init__(self, index: GovernedIndex) -> None:
        self.index = index

    async def read_result(
        self, ctx: RequestContext, reference: Ref, *, as_of: Instant
    ) -> StoredCitation:
        """Recheck both revisions and explicit standing. Never release the old scores or counts."""
        policy = self.index.policy
        decision = await policy.enforce(ctx, "retrieval.query", reference)
        if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
            raise InvalidValue("Supply an explicit timezone-aware as_of.")
        async with transaction(policy.store, ctx, write=False) as unit:
            view = await audience(unit, ctx, decision.policy_epoch)
            saved = await (await unit.repository(RetrievalResult)).get(reference)
            plan = await (await unit.repository(RetrievalPlan)).get(saved.plan)
            original = await (await unit.repository(PolicyDecision)).get(saved.access_decision)
            if (
                saved.created_by != ctx.principal
                or plan.created_by != ctx.principal
                or saved.source not in plan.sources
                or original.principal != ctx.principal
                or original.action != "retrieval.query"
                or original.effect == "deny"
            ):
                raise MissingRecord("Retrieval result unavailable.")
            standing = await self._standing(unit, view, saved, plan.history, as_of)
            return StoredCitation(
                reference,
                saved.plan,
                saved.source,
                saved.access_decision,
                saved.object_ref,
                saved.locator,
                saved.outcome,
                saved.method,
                standing,
            )

    @staticmethod
    async def _standing(
        unit: SecurityUnit, view: Audience, saved: RetrievalResult, history: bool, as_of: datetime
    ) -> tuple[Standing, ...]:
        if saved.evidence or (
            saved.outcome == "found"
            and (
                saved.object_ref is None
                or saved.locator is None
                or saved.method not in ("lexical", "vector", "fused")
            )
        ):
            raise MissingRecord("Retrieval result unavailable.")
        if saved.object_ref is None:
            return ()
        repo = await unit.repository(InformationObject)
        obj = await repo.get(saved.object_ref)
        head = await object_head(
            await source_data(unit), obj.provenance.source, obj.provenance.locator
        )
        if (
            head is None
            or head.object_ref.id != obj.id
            or head.deleted
            or head.withheld
            or saved.source != obj.provenance.source
            or not readable(view, obj)
            or not readable(view, await repo.get(head.object_ref))
            or as_of < obj.validity.valid_from
        ):
            raise MissingRecord("Retrieval result unavailable.")
        labels: list[Standing] = []
        if (
            head.object_ref != saved.object_ref
            or obj.lifecycle_status == LifecycleStatus.SUPERSEDED
        ):
            labels.append("superseded")
        if obj.lifecycle_status == LifecycleStatus.REVOKED:
            labels.append("revoked")
        if obj.validity.valid_until is not None and obj.validity.valid_until <= as_of:
            labels.append("expired")
        if labels and not history:
            raise MissingRecord("Retrieval result unavailable.")
        return tuple(labels)
