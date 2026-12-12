"""Validate untrusted step declarations without interpreting their content."""

from graphlib import CycleError, TopologicalSorter

from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import Plan


def required_capabilities(plan: Plan) -> tuple[Ref, ...]:
    """Check the dependency graph and return the exact revisions that need access checks."""
    if plan.task.tenant != plan.tenant or (
        plan.previous is not None and plan.previous.tenant != plan.tenant
    ):
        raise InvalidValue("The plan, task and predecessor must belong to one tenant.")
    graph = {step.key: step.dependencies for step in plan.steps}
    if len(graph) != len(plan.steps):
        raise InvalidValue("Plan step keys must be unique.")
    if any(
        dependency not in graph for dependencies in graph.values() for dependency in dependencies
    ):
        raise InvalidValue("A plan dependency names a missing step.")
    if any(step.capability.tenant != plan.tenant for step in plan.steps):
        raise InvalidValue("Every step must use a capability from the plan tenant.")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError:
        raise InvalidValue("The plan contains a dependency cycle.") from None
    return tuple(dict.fromkeys(step.capability for step in plan.steps))
