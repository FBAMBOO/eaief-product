"""Compose a real action store, approval policy, budget, controlled target and broker."""

from types import SimpleNamespace

from eaief.kernel.canonical import digest
from eaief.model import (
    ApprovalBinding,
    BudgetQuantity,
    DecideApproval,
    Evidence,
    JsonObject,
    RequestApproval,
)
from eaief.model.information import AuthorityScope, Validity
from eaief.ports import transaction
from eaief.services.approvals import ApprovalPolicies, ApprovalRequests
from eaief.services.execution import ExecutionBroker, ToolRoute
from eaief.services.execution.journal import execution_ref
from tests.governed_actions import setup, validated
from tests.integration.test_budget_ledger import definition
from tests.policy.examples import permit
from tests.simulators.actions import Instrument


async def scenario(
    world,
    path,
    *,
    action=None,
    veto=True,
    approval=True,
    reapprove=False,
    idempotent=False,
    mode="normal",
    operations=("status", "readback", "cancel", "compensate"),
    cap_unit="calls",
    effect="reversible_write",
    prepare_only=False,
):
    build = setup if prepare_only else validated
    c = await build(
        world,
        cost_unit=cap_unit,
        supported_operations=operations,
        supports_idempotency=idempotent,
        effect=effect,
    )
    if prepare_only:
        await c.planning.install_profile(
            world.request(), c.profile, JsonObject({"checks": ["step_criteria"]})
        )
    destination = world.target(prefix="dst")
    if action is None:
        intent = c.intent(scope="single")
    else:
        fields = {"operation": action["operation"], "reading": action["reading"]}
        intent = c.intent(
            scope="single",
            parameters=JsonObject(fields),
            expected_effect=digest({action["operation"]: action["reading"]}),
            idempotency_key=action["id"],
        )
    people = []
    policy = None
    obligation = []
    if approval:
        for name in ("Lee", "Robin", "Sam"):
            person = await world.identity.create_principal(
                world.request(), world.target(prefix="pri"), name
            )
            people.append(
                await world.authenticate((await world.issue_key(world.request(), person)).take())
            )
        policy = JsonObject(
            {
                "eligible_principals": [person.principal for person in people],
                "quorum": 2,
                "lifetime_seconds": 120 if prepare_only else 3600,
                "separation_of_duties": "exclude_requester",
                "rejection_ends_request": veto,
                "reapprove_on_resume": reapprove,
            }
        )
        obligation = ["approval." + digest(policy.unpack()).removeprefix("sha256:")]
    rules = (
        permit("*"),
        permit("admin.approval.policy.install", id="install"),
        permit("tool.submit", id="submit", obligations=obligation),
    )
    await world.install(*rules, destinations={destination.id: "internal"})
    if policy:
        await ApprovalPolicies(world.service).install(world.request(), policy)
    now = world.database.clock.now()
    evidence = Evidence(
        **c.ex.envelope("evd"),
        object_ref=world.target(kind="information", prefix="obj"),
        subjects=("instrument",),
        predicate="observed",
        conclusion="Instrument readback",
        authority=AuthorityScope(
            domain="workshop", subjects=("instrument",), predicates=("observed",)
        ),
        validity=Validity(valid_from=now, recorded_at=now),
        record_status="final",
        locator="instrument ledger",
    )
    async with transaction(world.database.store, world.ctx) as u:
        await (await u.repository(Evidence)).append(evidence, 0)
    instrument = Instrument(path, c.ref("evidence", evidence), c.ex)
    instrument.mode = mode
    tool = c.registry.tool(c.ref("adapter", c.manifest))
    tool.instrument = instrument
    route = instrument_route(destination)
    broker = ExecutionBroker(c.admission, {(c.cap, intent.target): route}, secrets={})
    if prepare_only:
        return SimpleNamespace(
            case=c,
            broker=broker,
            instrument=instrument,
            people=people,
            policy=policy,
            intent=intent,
            route=route,
            rules=rules,
            destination=destination,
        )
    await broker.budgets.configure(world.request(), definition(world, c.task, "task", 100))
    cmd = c.execution(intent)
    queued = await broker.queue(world.request(), cmd)
    request = None
    if approval:
        bound = ApprovalBinding(
            intent_digest=action_address(intent), plan=intent.plan, policy_decision=queued.decision
        )
        ask = c.command(RequestApproval, binding=bound, reason="Review the observed value")
        request = await ApprovalRequests(world.service).request(world.request(), ask, queued.intent)

    def vote(choice="approved", address=None):
        return c.command(
            DecideApproval,
            request=request,
            binding_digest=address or digest(bound.model_dump(mode="json")),
            decision=choice,
            reason="Reviewed measurement",
        )

    async def cast_vote(person, choice="approved"):
        return await broker.approvals.decide(world.request(person), vote(choice))

    async def submit():
        return await broker.submit(world.request(), execution_ref(queued), request)

    return SimpleNamespace(
        case=c,
        broker=broker,
        instrument=instrument,
        people=people,
        policy=policy,
        request=request,
        vote=vote,
        cast_vote=cast_vote,
        submit=submit,
        intent=intent,
        queued=queued,
        route=route,
        command=cmd,
        rules=rules,
        bound=bound if approval else None,
    )


def action_address(intent):
    from eaief.services.planning import action_digest

    return action_digest(intent)


def instrument_route(destination):
    return ToolRoute(
        "instrument",
        destination,
        "internal",
        "single",
        BudgetQuantity(dimension="calls", unit="calls", value=1),
        "observation",
        60,
        30,
        2,
        1,
        1024,
        {},
        {},
        True,
        lambda document: document.unpack() == {"refusal": "instrument closed"},
    )
