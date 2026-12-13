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


@dataclass(frozen=True)
class StageSpec:
    name: str
    phase: str
    states: tuple[TaskState, ...]
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    operations: tuple[str, ...]
    notices: tuple[str, ...]
    budgets: tuple[str, ...]
    external: bool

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
    external: bool = False,
) -> StageSpec:
    # The policy notice belongs to every admission. Task edges are named by
    # their actual endpoints, never by a synthetic stage event.
    return StageSpec(
        f"RUN-{number:02}",
        phase,
        tuple(TaskState(state) for state in states.split()),
        tuple(inputs.split()),
        tuple(outputs.split()),
        tuple(operations.split()),
        tuple(f"eaief.{stem}.v1" for stem in ("policy.decided", *notices.split())),
        tuple(budgets.split()),
        external,
    )


_ROWS = (
    _row(1, "intake", "received", "text", "prompt", "intake.prompt"),
    _row(2, "intake", "received", "prompt identity", "request", "intake.envelope"),
    _row(
        3,
        "intake",
        "received",
        "request fields",
        "specification task",
        "specifications.submit_bound specifications.from_prompt",
        "validation.completed task.received model.invoked budget.changed",
        "model",
        external=True,
    ),
    _row(
        4,
        "requirements",
        "scoped enriching",
        "specification",
        "profile",
        "profiles.install_configured profiles.derive",
        "requirement.changed validation.completed model.invoked budget.changed",
        "model",
        external=True,
    ),
    _row(
        5,
        "requirements",
        "enriching",
        "specification profile",
        "report gaps",
        "requirements.evaluate",
        "gate.evaluated gap.changed conflict.opened",
    ),
    _row(6, "enrichment", "enriching", "report gaps", "scope", "enrichment.discover"),
    _row(7, "enrichment", "enriching", "gaps scope", "plans keys", "enrichment.plan"),
    _row(
        8,
        "enrichment",
        "enriching",
        "plans bounds",
        "results receipts",
        "ledger.accounted_call retrieval.execute",
        "model.invoked budget.changed",
        "retrieval embedding",
        external=True,
    ),
    _row(
        9,
        "enrichment",
        "enriching",
        "results",
        "witnesses",
        "retrieval.read_result",
        "conflict.opened",
    ),
    _row(
        10,
        "enrichment",
        "enriching",
        "witnesses definitions",
        "evidence",
        "catalogue.resolve",
        "conflict.opened",
    ),
    _row(
        11,
        "enrichment",
        "enriching",
        "evidence gaps",
        "report stop",
        "requirements.evaluate",
        "gap.changed gate.evaluated",
    ),
    _row(
        12,
        "context",
        "enriching",
        "report destination",
        "package",
        "context.project",
        "context.projected model.invoked budget.changed",
        "count",
        external=True,
    ),
    _row(
        13,
        "context",
        "enriching planning validating",
        "package purpose",
        "input observation",
        "context.prepare_context calls.complete_context",
        "model.invoked budget.changed",
        "model",
        external=True,
    ),
    _row(
        14,
        "plan",
        "planning",
        "package proposal",
        "plan validation",
        "calls.complete_context planning.propose planning.validate",
        "model.invoked budget.changed plan.proposed plan.validated",
        "model",
        external=True,
    ),
    _row(
        15,
        "plan",
        "planning awaiting_approval",
        "plan risk",
        "admission approval",
        "admission.admit approvals.request approvals.current_request broker.queue",
    ),
    _row(
        16,
        "act",
        "executing cancel_requested reconciling",
        "intent grants",
        "execution receipts",
        "broker.submit broker.reconcile broker.disposition",
        "receipt.observed budget.changed",
        "tool",
        external=True,
    ),
    _row(
        17,
        "plan",
        "validating reconciling enriching planning",
        "execution gaps",
        "disposition",
        "broker.disposition requirements.report_gap",
        "gap.changed",
    ),
    _row(
        18,
        "act",
        "validating enriching",
        "results report",
        "package observation",
        "context.reopen context.project calls.complete_context",
        "context.projected model.invoked budget.changed",
        "model count",
        external=True,
    ),
    _row(
        19,
        "validation",
        "validating",
        "observation package",
        "validation delivery",
        "gate.release",
        "validation.completed result.released budget.changed model.invoked",
        "verification",
        external=True,
    ),
    _row(20, "delivery", "validating", "delivery review", "view outcome", "reader.read"),
    _row(
        21,
        "learn",
        "validating completed partial",
        "outcome",
        "deferral",
        "workflow.defer_learning",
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
