"""Publish verified context inputs and their event in the egress decision transaction."""

from dataclasses import dataclass

from eaief.kernel.canonical import canonical_json
from eaief.kernel.context import RequestContext
from eaief.kernel.refs import Ref
from eaief.model import (
    ContextPackage,
    Event,
    JsonObject,
    PolicyDecision,
    ProjectContext,
    RevisionNotice,
    TokenUsage,
)
from eaief.model.context import ContextBudget, StrategyVersion
from eaief.model.context_address import content_address, context_ref, lineage
from eaief.ports import SecurityUnit
from eaief.ports.context_storage import context_data
from eaief.services.policy import Enforcement

from .counting import CountTokens, RemoteCount
from .differences import record_versions
from .invalidation import index_dependencies
from .render import FORMAT
from .selection import Selection
from .strategies import COMPRESSION, ORDER


@dataclass(frozen=True)
class ContextDestination:
    """Bind a registered adapter to its policy destination and configured local WP-08 counter."""

    resource: Ref
    model: str
    tokenizer: StrategyVersion
    local_count_tokens: CountTokens
    budget: ContextBudget | None = None
    order: StrategyVersion = ORDER
    compression: StrategyVersion = COMPRESSION
    estimator: CountTokens | None = None
    remote_counter: RemoteCount | None = None
    output_schema: JsonObject | None = None


async def publish_package(
    unit: SecurityUnit,
    policy: Enforcement,
    ctx: RequestContext,
    command: ProjectContext,
    selection: Selection,
    destination: ContextDestination,
    budget: ContextBudget,
    total: TokenUsage,
    decision: PolicyDecision,
    unavailable: frozenset[tuple[Ref, str]],
) -> ContextPackage:
    """Reuse an existing address or append the next revision, once per distinct input."""
    group = lineage(command.task, command.stage, command.adapter)
    data = await context_data(unit)
    previous = await data.head(group)
    pins = (
        len(selection.gate.specification.constraints)
        + len(selection.gate.publication.condition_details)
        + len(selection.gaps)
        + sum(item.pinned for item in selection.items)
    )
    doc = ContextPackage(
        id=previous.id if previous else policy.ids.new("ctx"),
        revision=previous.revision + 1 if previous else 1,
        tenant=ctx.tenant,
        created_at=policy.clock.now(),
        created_by=ctx.principal,
        task=command.task,
        items=selection.items,
        tokens=total,
        pins_required=pins,
        pins_retained=pins,
        relevant_tokens=TokenUsage(basis="unknown", count=None),
        cached_tokens=TokenUsage(basis="unknown", count=None),
        output_schema=destination.output_schema,
        classification=selection.classification,
        egress_decision=Ref("policy_decision", decision.id, decision.revision, ctx.tenant),
        stage=command.stage,
        destination=command.adapter,
        egress_resource=destination.resource,
        model_name=destination.model,
        purpose=ctx.purpose,
        sufficiency_report=selection.gate.publication.report,
        predecessor=previous,
        policy_revision=decision.policy_epoch,
        specification=selection.gate.specification,
        specification_origin=selection.gate.origin,
        conditions=selection.gate.publication.condition_details,
        open_gaps=selection.gaps,
        conflicts=selection.conflicts,
        omissions=selection.omissions,
        render_format=FORMAT,
        strategies=(destination.order, destination.compression),
        budget=budget,
        tokenizer=destination.tokenizer,
        as_of=selection.gate.publication.as_of,
        known_at=selection.gate.publication.known_at,
    )
    address = content_address(doc)
    found = await data.find(group, address)
    if found:
        package = await data.get(found)
    else:
        package = ContextPackage.model_validate_json(
            canonical_json(
                doc.model_dump(mode="json", exclude={"digest"}) | {"content_digest": address}
            )
        )
        await data.append(package)
        await index_dependencies(unit, package)
        await record_versions(unit, policy, ctx, context_ref(package), package.task, unavailable)
        await (await unit.outbox()).append(
            Event(
                id=policy.ids.new("evt"),
                revision=1,
                tenant=ctx.tenant,
                createdat=package.created_at,
                createdby=ctx.principal,
                source="urn:eaief:context",
                subject=package.id,
                time=package.created_at,
                type="eaief.context.projected.v1",
                data=RevisionNotice(
                    kind="revision",
                    record=context_ref(package),
                    evidence=(selection.gate.publication.report,),
                    reason="projected",
                ),
            )
        )
    return package
