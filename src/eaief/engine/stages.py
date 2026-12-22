"""The stage catalogue. Configuration chooses the pipeline and bounds for a task type."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from eaief.services.task_intake import select_mode as select_mode
from eaief.services.workflow import (
    ConfigurationError,
    ControlMode,
    Disposition,
    InvalidValue,
    TaskOutcome,
    TaskState,
)

# A branch notice is emitted only when its key holds in that execution. Each key is
# decided by a stored record, never by the outbox.
BRANCHES = MappingProxyType(
    {
        "denied": "A policy decision stored in this execution denies its action.",
        "task_created": "Intake stores the task record.",
        "report_stored": "The requirements gate stores a new sufficiency report.",
        "gap_stored": "A new gap record is stored.",
        "ledger_changed": "A budget reservation is stored or revised.",
        "observation_stored": "A model observation is stored.",
        "package_stored": "A context package is stored.",
        "plan_stored": "A proposed plan is stored.",
        "plan_validated": "A validation of the proposed plan is stored.",
        "receipt_stored": "An execution receipt is stored.",
        "released": "The stored delivery is released or qualified.",
    }
)
# Families of state-change notices: task edges from ``states``, approval and execution
# edges only on the rows whose services write those records.
EDGES = ("task", "approval", "execution")


@dataclass(frozen=True)
class StageSpec:
    """What the built stage does: its service calls and the notices those calls write.

    ``notices`` are emitted by every execution that reaches its service work. ``branches``
    pair a key of ``BRANCHES`` with the type emitted when that key holds. ``within`` names
    the pipeline row whose execution performs a round-internal row.
    """

    name: str
    phase: str
    states: tuple[TaskState, ...]
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    operations: tuple[str, ...]
    notices: tuple[str, ...]
    budgets: tuple[str, ...]
    external: bool
    branches: tuple[tuple[str, str], ...] = ()
    edges: tuple[str, ...] = ()
    within: str | None = None

    @property
    def span(self) -> str:
        return f"eaief.stage.{self.name}"


def _row(
    number: int,
    phase: str,
    states: str,
    inputs: str,
    outputs: str,
    operations: str,
    notices: str = "",
    budgets: str = "",
    *,
    branches: str = "",
    edges: str = "task",
    external: bool = False,
    within: str | None = None,
) -> StageSpec:
    # Every execution records its policy decision; a denial adds the audit notice.
    # Task edges are named by their actual endpoints, never by a synthetic stage event.
    # A round-internal row runs inside its owner's execution and declares nothing itself.
    executed = within is None
    pairs = [pair.split("=") for pair in branches.split()]
    return StageSpec(
        f"RUN-{number:02}",
        phase,
        tuple(TaskState(state) for state in states.split()),
        tuple(inputs.split()),
        tuple(outputs.split()),
        tuple(operations.split()),
        tuple(
            f"eaief.{stem}.v1"
            for stem in (("policy.decided",) if executed else ()) + tuple(notices.split())
        ),
        tuple(budgets.split()),
        external,
        tuple(
            (key, f"eaief.{stem}.v1")
            for key, stem in ([("denied", "audit.denied")] if executed else []) + pairs
        ),
        tuple(edges.split()) if executed else (),
        within,
    )


_ROWS = (
    _row(1, "intake", "received", "text", "prompt", "intake.prompt", edges=""),
    _row(2, "intake", "received", "prompt identity", "request", "intake.envelope", edges=""),
    _row(
        3,
        "intake",
        "received",
        "request fields",
        "specification task",
        "specifications.submit_bound specifications.from_prompt",
        "validation.completed",
        "model",
        branches="task_created=task.received observation_stored=model.invoked"
        " ledger_changed=budget.changed",
        external=True,
    ),
    _row(
        4,
        "requirements",
        "scoped enriching",
        "specification",
        "profile",
        "profiles.select",
    ),
    _row(
        5,
        "requirements",
        "enriching",
        "specification profile",
        "report gaps",
        "requirements.evaluate",
        branches="report_stored=gate.evaluated gap_stored=gap.changed",
    ),
    _row(
        6,
        "enrichment",
        "enriching",
        "report gaps",
        "scope",
        "enrichment.discover",
        within="RUN-08",
    ),
    _row(
        7, "enrichment", "enriching", "gaps scope", "plans keys", "enrichment.plan", within="RUN-08"
    ),
    _row(
        8,
        "enrichment",
        "enriching",
        "plans bounds",
        "results receipts",
        "ledger.accounted_call retrieval.execute requirements.evaluate",
        budgets="retrieval embedding",
        branches="report_stored=gate.evaluated gap_stored=gap.changed"
        " ledger_changed=budget.changed observation_stored=model.invoked",
        external=True,
    ),
    _row(
        9,
        "enrichment",
        "enriching",
        "results",
        "witnesses",
        "retrieval.read_result",
        within="RUN-08",
    ),
    _row(
        10,
        "enrichment",
        "enriching",
        "witnesses definitions",
        "evidence",
        "catalogue.resolve",
        within="RUN-08",
    ),
    _row(
        11,
        "enrichment",
        "enriching",
        "evidence gaps",
        "report stop",
        "clarifications.prepare",
    ),
    _row(
        12,
        "context",
        "enriching",
        "report destination",
        "package",
        "context.project",
        budgets="count",
        branches="package_stored=context.projected ledger_changed=budget.changed",
        external=True,
    ),
    _row(
        13,
        "context",
        "enriching planning validating",
        "package purpose",
        "input observation",
        "context.reopen context.project calls.complete_context",
        budgets="model",
        branches="package_stored=context.projected ledger_changed=budget.changed"
        " observation_stored=model.invoked",
        external=True,
    ),
    _row(
        14,
        "plan",
        "planning",
        "package proposal",
        "plan validation",
        "calls.complete_context planning.propose planning.validate",
        budgets="model",
        branches="observation_stored=model.invoked ledger_changed=budget.changed"
        " plan_stored=plan.proposed plan_validated=plan.validated",
        external=True,
    ),
    _row(
        15,
        "plan",
        "planning awaiting_approval",
        "plan risk",
        "admission approval",
        "broker.assess approvals.request approvals.current_request",
    ),
    _row(
        16,
        "act",
        "executing cancel_requested reconciling",
        "intent grants",
        "execution receipts",
        "broker.request broker.submit broker.reconcile",
        budgets="tool",
        branches="ledger_changed=budget.changed receipt_stored=receipt.observed",
        edges="task approval execution",
        external=True,
    ),
    _row(
        17,
        "plan",
        "validating reconciling enriching planning",
        "execution gaps",
        "disposition",
        "broker.disposition",
    ),
    _row(
        18,
        "act",
        "validating enriching",
        "results report",
        "package observation",
        "context.project calls.complete_context",
        budgets="model count",
        branches="package_stored=context.projected ledger_changed=budget.changed"
        " observation_stored=model.invoked",
        external=True,
    ),
    _row(
        19,
        "validation",
        "validating",
        "observation package",
        "validation delivery",
        "gate.release",
        "validation.completed",
        "verification",
        branches="released=result.released gap_stored=gap.changed"
        " ledger_changed=budget.changed observation_stored=model.invoked",
        external=True,
    ),
    _row(
        20,
        "delivery",
        "validating",
        "delivery review",
        "view outcome",
        "reader.read reviews.prepare",
    ),
    # The terminal step closes a waiting review or reads the delivery and decides the outcome,
    # and in the same transaction schedules a learning batch for a delivered result. The learning
    # worker runs afterwards under its own principal (knowledge.learn): it takes in feedback,
    # proposes candidates through knowledge.propose and records evaluation as deferred to WP-18.
    _row(
        21,
        "learn",
        "validating completed partial",
        "outcome",
        "outcome learning.batch",
        "reader.read reviews.close knowledge.schedule",
    ),
)
STAGES = MappingProxyType({row.name: row for row in _ROWS})


def pipeline(names: tuple[str, ...], mode: ControlMode, *, model: bool) -> tuple[StageSpec, ...]:
    """Validate fixed pipeline structure before a worker can acquire a lease."""
    if not names or len(set(names)) != len(names) or any(name not in STAGES for name in names):
        raise ConfigurationError("Configure one occurrence of each selected stage.")
    stages = tuple(STAGES[name] for name in names)
    if tuple(sorted(names)) != names or names[:3] != ("RUN-01", "RUN-02", "RUN-03"):
        raise ConfigurationError("Configure the intake and stage sequence in order.")
    if mode != ControlMode.AGENT_AUTONOMOUS:
        required = {"RUN-11", "RUN-19", "RUN-20"}
        if "RUN-16" in names:
            required.add("RUN-15")
        if not required.issubset(names):
            raise ConfigurationError("Missing mandatory control stage.")
    if not model and {"RUN-13", "RUN-18"}.intersection(names):
        raise ConfigurationError("Supply a model provider for the configured pipeline.")
    return stages


@dataclass(frozen=True)
class Destination:
    """A task label only. No reader is authorized by this result."""

    state: TaskState
    outcome: TaskOutcome | None = None
    reason: Literal["unassessed"] | None = None
    review: bool = False


def destination(
    decision: str,
    disposition: Disposition | None,
    mode: ControlMode,
    *,
    review: Literal["release", "withhold", "expired"] | None = None,
) -> Destination:
    """Apply a stored sufficiency decision before interpreting delivery or review."""
    if decision == "not_evaluated":
        return Destination(TaskState.BLOCKED, reason="unassessed")
    if decision == "blocked":
        return Destination(TaskState.BLOCKED)
    if decision == "awaiting_input":
        return Destination(TaskState.WAITING_HUMAN)
    if decision not in {"conditional", "ready", "not_applicable"}:
        raise InvalidValue("Unknown sufficiency decision.")
    if review is not None and disposition != "escalated":
        raise InvalidValue("Review requires a current escalation.")
    if disposition == "escalated":
        if review is None:
            return Destination(TaskState.VALIDATING, review=True)
        if review == "release":
            return Destination(TaskState.PARTIAL, "released_by_review")
        if review == "withhold":
            return Destination(TaskState.PARTIAL, "withheld_by_review")
        if review == "expired":
            return Destination(TaskState.PARTIAL, "review_expired")
        raise InvalidValue("Unknown review decision.")
    if disposition == "released":
        if decision == "conditional":
            return Destination(TaskState.PARTIAL, "conditional")
        return Destination(TaskState.COMPLETED, "released")
    if disposition in ("qualified", "withheld"):
        return Destination(TaskState.PARTIAL, disposition)
    if disposition is None and mode == ControlMode.AGENT_AUTONOMOUS:
        return Destination(TaskState.PARTIAL, "ungated")
    raise InvalidValue("A current delivery is required.")
