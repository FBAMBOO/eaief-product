"""A synthetic task, installed Tool manifest and policy-governed service entry points."""

from dataclasses import dataclass

from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.model import (
    ActionIntent,
    JsonObject,
    Plan,
    PlanStep,
    ProposePlan,
    RegisterCapability,
    RequestExecution,
    Task,
    ValidatePlan,
)
from eaief.model.state_machines import TaskState
from eaief.ports import transaction
from eaief.services.capabilities import CapabilityRegistry
from eaief.services.planning import IntentAdmission, Planning
from tests.policy.examples import permit
from tests.simulators.actions import SimulatedTool
from tests.storage.examples import Examples
from tests.unit.test_governed_action_validation import adapter, descriptor, installed


@dataclass
class Case:
    world: object
    ex: Examples
    manifest: object
    registry: CapabilityRegistry
    planning: Planning
    admission: IntentAdmission
    task: Ref
    cap: Ref
    plan: Plan
    profile: Ref

    def command(self, model, **fields):
        return model(**self.ex.envelope("cmd"), idempotency_key=self.ex.ids.new("req"), **fields)

    def registration(self, cap):
        return self.command(
            RegisterCapability, capability=cap, adapter=self.ref("adapter", self.manifest)
        )

    def proposed(self, plan=None):
        return self.command(ProposePlan, plan=plan or self.plan)

    def validation(self, plan=None, profile=None):
        return self.command(
            ValidatePlan, plan=self.ref("plan", plan or self.plan), profile=profile or self.profile
        )

    def intent(self, **changes):
        fields = dict(
            task=self.task,
            plan=self.ref("plan", self.plan),
            step=self.plan.steps[0].key,
            capability=self.cap,
            target=self.world.target(),
            parameters=JsonObject({"reading": 4}),
            expected_effect=digest({"accepted": 4}),
            idempotency_key="one measurement",
            data_classification="internal",
            scope="one instrument",
        )
        return ActionIntent(**(self.ex.envelope("act") | fields | changes))

    def execution(self, intent):
        return self.command(RequestExecution, intent=intent)

    @staticmethod
    def ref(kind, record):
        return Ref(kind, record.id, record.revision, record.tenant)


async def setup(world, **capability_fields):
    await world.install(permit("*"))
    ex = Examples(world.database.clock, world.ctx)
    manifest = adapter(ex)
    registry = CapabilityRegistry(world.service, installed(manifest))
    planning = Planning(registry)
    target = Task(
        **ex.envelope("tsk"),
        request=world.target(prefix="req"),
        specification=world.target(kind="specification", prefix="spc"),
        state=TaskState.PLANNING,
    )
    async with transaction(world.database.store, world.ctx) as unit:
        await (await unit.repository(Task)).append(target, 0)
        await (await unit.repository(type(manifest))).append(manifest, 0)
    cap = descriptor(
        ex,
        permissions=("observations.record",),
        **capability_fields,
        input_schema=JsonObject(
            {
                "type": "object",
                "required": ["reading"],
                "properties": {"reading": {"type": "integer"}},
            }
        ),
    )
    registry.configured[Case.ref("adapter", manifest)] = SimulatedTool(cap)
    cap_ref = Case.ref("capability", cap)
    task = Case.ref("task", target)
    plan = Plan(
        **ex.envelope("pln"),
        task=task,
        steps=(
            PlanStep(
                key="observe",
                capability=cap_ref,
                dependencies=(),
                criteria=("review the reading",),
                control_points=(),
            ),
        ),
    )
    case = Case(
        world,
        ex,
        manifest,
        registry,
        planning,
        IntentAdmission(planning),
        task,
        cap_ref,
        plan,
        world.target(prefix="vpf"),
    )
    await registry.register(world.request(), case.registration(cap))
    return case


async def validated(world, **capability_fields):
    case = await setup(world, **capability_fields)
    await case.planning.install_profile(
        world.request(), case.profile, JsonObject({"checks": ["step_criteria"]})
    )
    await case.planning.propose(world.request(), case.proposed())
    await case.planning.validate(world.request(), case.validation())
    return case
