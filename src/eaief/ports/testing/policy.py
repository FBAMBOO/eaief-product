"""Portable policy decision table and delivery behaviour checks for adapter authors."""

from collections.abc import Awaitable, Callable
from dataclasses import replace

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import EAIEFError, InvalidValue, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import Event, JsonObject, PolicyRequest
from eaief.model.base import JSONSchema
from eaief.model.policy import epoch
from eaief.ports.adapters import EventSink, PolicyEngine

from .storage import require


async def check_action_selectors(adapter: PolicyEngine, ctx: RequestContext, resource: Ref) -> None:
    """Check wildcard scope for both effects, including a control with the condition false."""
    actions = {
        "admin.key.issue",
        "admin.key.revoke",
        "admin.role.set",
        "report.read",
        "document.read",
    }
    administrative = {"admin.key.issue", "admin.key.revoke", "admin.role.set"}
    # Each row lists the actions the selector can grant and those it can forbid.
    scopes = [
        ("*", {"report.read", "document.read"}, actions),
        ("admin.*", administrative, administrative),
        (
            "admin.key.*",
            {"admin.key.issue", "admin.key.revoke"},
            {"admin.key.issue", "admin.key.revoke"},
        ),
        ("admin.key.issue", {"admin.key.issue"}, {"admin.key.issue"}),
        ("report.*", {"report.read"}, {"report.read"}),
    ]
    for selector, grants, forbids in scopes:
        for effect, matches in (("permit", grants), ("forbid", forbids)):
            rules: list[JSONSchema] = []
            if effect == "forbid":
                rules.extend(
                    [
                        {"id": "ordinary", "action": "*", "effect": "permit"},
                        {"id": "administrator", "action": "admin.*", "effect": "permit"},
                    ]
                )
            rules.append(
                {
                    "id": "candidate",
                    "action": selector,
                    "effect": effect,
                    "when": [
                        {
                            "attribute": "resource.attributes.state",
                            "op": "equals",
                            "value": "selected",
                        }
                    ],
                }
            )
            document = JsonObject(
                {
                    "rules": rules,
                    "lattice": {"default": "ordinary", "levels": {"ordinary": []}},
                    "destinations": {},
                }
            )
            await adapter.load(ctx, document)
            for action in sorted(actions):
                for state in ("selected", "control"):
                    applies = action in matches and state == "selected"
                    permitted = applies if effect == "permit" else not applies
                    request = PolicyRequest(
                        action=action, resource=resource, attributes=JsonObject({"state": state})
                    )
                    decision = await adapter.decide(ctx, request)
                    require(
                        decision.effect == ("permit" if permitted else "deny"),
                        f"Unexpected {effect} decision for {selector} on {action} ({state}).",
                    )


async def check_policy(adapter: PolicyEngine, ctx: RequestContext, resource: Ref) -> None:
    """Use a fresh adapter. Check all eight A1 rows and that invalid loads preserve the last revision."""
    rule: JSONSchema = {"id": "read", "action": "read", "effect": "permit"}
    error: JSONSchema = {
        "id": "condition",
        "action": "read",
        "effect": "forbid",
        "when": [{"attribute": "resource.attributes.status", "op": "equals", "value": "closed"}],
    }
    request = PolicyRequest(action="read", resource=resource, attributes=JsonObject({}))
    empty = await adapter.decide(ctx, request)
    require(empty.effect == "deny" and not empty.obligations, "No active policy must deny.")
    rows: list[tuple[str, list[JSONSchema], JSONSchema, str, tuple[str, ...]]] = [
        ("permit", [rule], {}, "permit", ()),
        ("deny", [rule | {"effect": "forbid"}], {}, "deny", ()),
        (
            "obligations",
            [rule | {"obligations": ["mask"]}],
            {},
            "permit_with_obligations",
            ("mask",),
        ),
        ("absent attribute", [rule, error], {}, "deny", ()),
        ("unmatched", [rule | {"action": "write"}], {}, "deny", ()),
        ("conflict", [rule, error], {"status": "closed"}, "deny", ()),
        ("evaluation error", [rule, error], {"status": ["closed"]}, "deny", ()),
        ("valid attribute", [rule, error], {"status": "open"}, "permit", ()),
    ]
    for op in ("equals", "contains"):
        left: JSONSchema = {"owner": ctx.principal if op == "equals" else [ctx.principal]}
        for effect in ("permit", "forbid"):
            pair: JSONSchema = {
                "id": "owner-rule",
                "action": "read",
                "effect": effect,
                "when": [
                    {
                        "attribute": "resource.attributes.owner",
                        "op": op,
                        "value_attribute": "principal.id",
                    }
                ],
            }
            both: list[JSONSchema] = [rule, pair] if effect == "forbid" else [pair]
            prefix = f"{op} {effect}"
            wrong: JSONSchema = {"owner": 1}
            rows[0:0] = [
                (
                    prefix + " matching attributes",
                    both,
                    left,
                    "deny" if effect == "forbid" else "permit",
                    (),
                ),
                (
                    prefix + " unmatched attributes",
                    both,
                    {"owner": "other" if op == "equals" else ["other"]},
                    "permit" if effect == "forbid" else "deny",
                    (),
                ),
                (prefix + " absent left", both, {}, "deny", ()),
                (prefix + " wrong left", both, wrong, "deny", ()),
            ]
            pair = dict(
                pair,
                when=[
                    {
                        "attribute": "resource.attributes.owner",
                        "op": op,
                        "value_attribute": "resource.attributes.subject",
                    }
                ],
            )
            both = [rule, pair] if effect == "forbid" else [pair]
            rows[0:0] = [
                (prefix + " absent right", both, left, "deny", ()),
                (prefix + " wrong right", both, left | {"subject": [ctx.principal]}, "deny", ()),
            ]
    for label, rules, attrs, effect, obligations in rows:
        # The fixture travels over the public JSON boundary, as it would from external policy data.
        data = JsonObject(
            {
                "lattice": {"default": "ordinary", "levels": {"ordinary": []}},
                "destinations": {},
                "rules": [dict(r) for r in rules],
            }
        )
        await adapter.load(ctx, data)
        value = await adapter.decide(
            ctx, PolicyRequest(action="read", resource=resource, attributes=JsonObject(attrs))
        )
        require(
            (value.effect, value.obligations, value.policy_epoch)
            == (effect, obligations, epoch(data)),
            f"Policy case failed: {label}",
        )
        reasons = await adapter.explain(ctx, value)
        if label in ("absent attribute", "evaluation error"):
            require(
                any("resource.attributes.status" in r for r in reasons),
                "Missing attribute explanation.",
            )
    try:
        await adapter.load(ctx, JsonObject({"unknown": "field"}))
    except InvalidValue:
        pass
    else:
        raise AssertionError("Invalid bundle accepted.")
    control = await adapter.decide(
        ctx,
        PolicyRequest(action="read", resource=resource, attributes=JsonObject({"status": "open"})),
    )
    require(
        control.effect == "permit" and control.policy_epoch == value.policy_epoch,
        "Rejected bundle changed active revision.",
    )
    other = replace(ctx, tenant=ctx.tenant + "-other")
    foreign = await adapter.decide(
        ctx,
        PolicyRequest(
            action="read",
            resource=replace(resource, tenant=other.tenant),
            attributes=JsonObject({"status": "open"}),
        ),
    )
    require(foreign.effect == "deny", "Foreign resource received a permit.")
    try:
        await adapter.explain(other, control)
    except PolicyDenied:
        pass
    else:
        raise AssertionError("Foreign caller received a decision explanation.")
    require(bool(await adapter.explain(ctx, control)), "Owning tenant lost its explanation.")
    await check_action_selectors(adapter, ctx, resource)


async def check_events(
    sink: EventSink,
    ctx: RequestContext,
    event: Event,
    observe: Callable[[], Awaitable[tuple[str, ...]]],
) -> None:
    """Exercise tenant refusal, successful acknowledgement and repeat delivery of the same event."""
    try:
        await sink.publish(replace(ctx, tenant=ctx.tenant + "-other"), event)
    except EAIEFError:
        pass
    else:
        raise AssertionError("Foreign event delivered.")
    require(await observe() == (), "Foreign event reached observer.")
    await sink.publish(ctx, event)
    await sink.publish(ctx, event)
    require(
        await observe() == (event.id, event.id), "Event identifier changed or delivery was lost."
    )
