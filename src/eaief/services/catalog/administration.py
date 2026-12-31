"""Policy-authorized identity rules, human decisions, proposals and conflict decisions."""

import json
from dataclasses import asdict, replace
from datetime import datetime

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import InformationObject, JsonObject, PolicyDecision, Source, Validity
from eaief.model.base import Value
from eaief.ports import SecurityUnit, transaction
from eaief.ports.catalogue_storage import catalogue_data
from eaief.ports.source_storage import source_data
from eaief.services.registry import TypeKey
from eaief.services.registry.catalog import record_validation, tenant_ref
from eaief.services.sources import Ingestion
from eaief.services.sources.objects import object_head

from .bindings import Binding
from .conflicts import decide, project_conflicts
from .derivation import Derivation
from .governance import Edge, original, relation, remember, wire_ref
from .matching import Rule
from .semantic import SemanticModel, local_locator
from .witnesses import audience, observation


class _AnswerRef(Value):
    ref: Ref


def result_ref(result: JsonObject) -> Ref:
    return _AnswerRef.model_validate_json(canonical_json(result.unpack())).ref


class Administration(Derivation):
    async def register_rule(self, ctx: RequestContext, source: Ref) -> Ref:
        """Allow this registered source's final, scoped equivalence observations to link identifiers."""

        async def apply(unit: SecurityUnit) -> JsonObject:
            await (await unit.repository(Source)).get(source)
            data = await catalogue_data(unit)
            now = await data.record_time(self.policy.clock.now())
            if not await data.entries("identity-rule", source.id, now):
                await remember(
                    data, "identity-rule", source.id, source.id, now, Rule(source=source.id)
                )
                await project_conflicts(unit, data, self.policy, ctx, (), now, all_claims=True)
                await record_validation(
                    unit,
                    self.policy,
                    ctx,
                    source,
                    "Registered the source as an authoritative identity rule.",
                )
            return wire_ref(source)

        out = await self.policy.change(
            ctx, "admin.catalogue.rule.register", source, wire_ref(source), apply
        )
        return result_ref(out)

    async def decide_equivalence(
        self,
        ctx: RequestContext,
        witness: Ref,
        decision: str,
        start: datetime,
        end: datetime | None = None,
    ) -> Ref:
        """Record a same or distinct decision over the exact identifiers and span supported by the witness."""
        args = JsonObject(
            {
                "witness": asdict(witness),
                "decision": decision,
                "start": start.isoformat(),
                "end": end.isoformat() if end else None,
            }
        )

        async def apply(unit: SecurityUnit) -> JsonObject:
            data = await catalogue_data(unit)
            view = await audience(unit, ctx)
            e = await original(unit, witness, ctx.tenant)
            observed = await observation(unit, view, await data.witness_hit(witness.id))
            if not observed.readable or observed.withheld:
                raise PolicyDenied("This witness is unavailable for an identity decision.")
            if (
                decision not in ("same", "distinct")
                or e.record_status != "final"
                or e.predicate != "equivalence"
                or len(e.subjects) != 2
                or json.loads(e.conclusion) != decision
                or start < e.validity.valid_from
                or (
                    e.validity.valid_until is not None
                    and (end is None or end > e.validity.valid_until)
                )
            ):
                raise InvalidValue(
                    "The identity decision requires an exact supporting observation and covered span."
                )
            at = await data.record_time(self.policy.clock.now())
            span = Validity(valid_from=start, valid_until=end, recorded_at=at)
            left, right = e.subjects
            ref = await relation(
                unit, data, self.policy, ctx, left, right, "equivalence", witness, span
            )
            obj = await (await unit.repository(InformationObject)).get(e.object_ref)
            edge = Edge(
                subjects=(left, right),
                value="same" if decision == "same" else "distinct",
                basis="human",
                witness=witness,
                source=obj.provenance.source.id,
                relation=ref,
                validity=span,
            )
            await remember(data, "edge", obj.provenance.source.id, ref.id, at, edge)
            await project_conflicts(unit, data, self.policy, ctx, (), at, all_claims=True)
            return wire_ref(ref)

        return result_ref(
            await self.policy.change(
                ctx, "admin.catalogue.equivalence.decide", witness, args, apply
            )
        )

    async def propose_equivalence(
        self, ctx: RequestContext, left: str, right: str, confidence: float, witness: Ref
    ) -> Ref:
        """Record a scored suggestion supported by evidence about both subjects."""
        args = JsonObject(
            {"subjects": [left, right], "confidence": confidence, "witness": asdict(witness)}
        )

        async def apply(unit: SecurityUnit) -> JsonObject:
            data = await catalogue_data(unit)
            e = await original(unit, witness, ctx.tenant)
            observed = await observation(
                unit, await audience(unit, ctx), await data.witness_hit(witness.id)
            )
            if not observed.readable or observed.withheld:
                raise PolicyDenied("The proposal requires a readable witness.")
            if left == right or set(e.subjects) != {left, right} or e.record_status != "final":
                raise InvalidValue("The proposal needs evidence about both exact identifiers.")
            at = await data.record_time(self.policy.clock.now())
            ref = Ref("other_registered", self.policy.ids.new("eqp"), 1, ctx.tenant)
            span = Validity(
                valid_from=e.validity.valid_from, valid_until=e.validity.valid_until, recorded_at=at
            )
            edge = Edge(
                subjects=(left, right),
                value="same",
                basis="proposal",
                witness=witness,
                source=e.object_ref.id,
                confidence=confidence,
                validity=span,
            )
            await remember(data, "edge", ref.id, ref.id, at, edge)
            await record_validation(
                unit,
                self.policy,
                ctx,
                ref,
                "Recorded an identity proposal with supporting evidence.",
            )
            return wire_ref(ref)

        return result_ref(
            await self.policy.change(
                ctx, "admin.catalogue.equivalence.propose", tenant_ref(ctx.tenant), args, apply
            )
        )

    async def resolve_conflict(
        self,
        ctx: RequestContext,
        conflict: Ref,
        prevailing: Ref,
        start: datetime,
        end: datetime | None = None,
    ) -> Ref:
        args = JsonObject(
            {
                "prevailing": asdict(prevailing),
                "start": start.isoformat(),
                "end": end.isoformat() if end else None,
            }
        )

        async def apply(unit: SecurityUnit) -> JsonObject:
            data = await catalogue_data(unit)
            at = await data.record_time(self.policy.clock.now())
            return wire_ref(
                await decide(unit, data, self.policy, ctx, conflict, prevailing, start, end, at)
            )

        return result_ref(
            await self.policy.change(ctx, "admin.catalogue.conflict.resolve", conflict, args, apply)
        )

    async def import_semantic_model(
        self, ctx: RequestContext, source: Ref, locator: str
    ) -> JsonObject:
        """Ingest a named local JSON file and atomically publish its definitions and relations."""
        await self.policy.enforce(ctx, "admin.catalogue.model.import", source)
        if not local_locator(locator):
            raise InvalidValue("Choose a relative local JSON file in the registered source.")
        async with transaction(self.policy.store, ctx, False) as unit:
            registered = await (await unit.repository(Source)).get(source)
            if registered.connector != "filesystem":
                raise InvalidValue(
                    "A semantic model requires a registered local filesystem source."
                )
        await Ingestion(self.sources).run(
            replace(ctx, request_id=self.policy.ids.new("req")), source
        )

        async def apply(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
            head = await object_head(await source_data(unit), source, locator)
            # A deleted model is not imported from its withdrawal copy (245.4.2, finding B).
            if head is None or head.withheld or head.deleted:
                raise InvalidValue("The registered local model is unavailable.")
            obj = await (await unit.repository(InformationObject)).get(head.object_ref)
            raw = await self._raw(ctx, unit, obj)
            try:
                model = SemanticModel.read(raw)
            except InvalidValue:
                model = None
            for name in ("eaief.definition", "eaief.relation"):
                key = TypeKey(tenant=ctx.tenant, name=name, version="1.0")
                spec = Binding(
                    type_key=key,
                    input="semantic_model",
                    locator=locator,
                    subjects="subjects",
                    predicate="predicate",
                    conclusion="conclusion",
                    status="status",
                    valid_from="valid_from",
                    valid_until="valid_until",
                )
                await self._bind(unit, ctx, source, spec)
                while (await self._batch(unit, ctx, decision, source, key, 1000)).unpack()[
                    "processed"
                ]:
                    pass
            if model is None:
                return JsonObject({"accepted": False})
            await record_validation(
                unit, self.policy, ctx, source, "Imported the registered local semantic model."
            )
            return JsonObject(
                {
                    "accepted": True,
                    "definitions": len(model.definitions),
                    "relations": len(model.relations),
                }
            )

        out = await self.policy.change_governed(
            ctx, "admin.catalogue.model.import", source, JsonObject({"locator": locator}), apply
        )
        if not out.unpack()["accepted"]:
            raise InvalidValue("The local semantic model failed validation.")
        return out
