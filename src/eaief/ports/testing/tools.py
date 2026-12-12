"""Reusable negative controls for the governed Tool binding convention."""

from collections.abc import Awaitable, Callable, Mapping

from eaief.kernel.context import RequestContext
from eaief.model import Capability, Execution, Receipt
from eaief.ports.adapters import Tool
from eaief.ports.tool_dispatch import (
    ToolAuthorityError,
    ToolDeadlineExceeded,
    ToolHandoff,
    ToolObservationUnavailable,
    ToolOutcomeUnknown,
    ToolUnsupported,
)

INVALID_AUTHORITIES = frozenset(
    {
        "unbound",
        "hand-built",
        "spent",
        "copied",
        "unpickled",
        "another-phase",
        "another-execution",
        "another-broker",
    }
)


async def check_tool_authority(
    cases: Mapping[str, Callable[[], Awaitable[object]]], target_calls: Callable[[], int]
) -> None:
    """Supply each faulty invocation and an independent target-side call counter."""
    if set(cases) != INVALID_AUTHORITIES:
        raise AssertionError("Every authority case needs an adapter invocation.")
    for name, invoke in cases.items():
        before = target_calls()
        try:
            await invoke()
        except ToolAuthorityError:
            if target_calls() != before:
                raise AssertionError(f"The target received a call for {name}.") from None
        else:
            raise AssertionError(f"The adapter accepted {name} authority.")


def check_tool_redaction(
    hand: ToolHandoff, errors: tuple[Exception, ...], log_messages: tuple[str, ...]
) -> None:
    """Require a nonempty secret control and inspect the public representations."""
    values = tuple(secret.get_secret_value() for secret in hand.credentials.values())
    if not values or not all(values):
        raise AssertionError("The test needs a nonempty synthetic secret.")
    inspected = [str(hand), repr(hand), *log_messages]
    for error in errors:
        inspected.extend((str(error), repr(error)))
    if any(secret in item for item in inspected for secret in values):
        raise AssertionError("A public representation includes a test secret.")


async def check_tool(
    tool: Tool,
    context: RequestContext,
    expected: Capability,
    invoke: Callable[[str], Awaitable[Execution | Receipt]],
    calls: Callable[[], tuple[tuple[str, int], ...]],
    effects: Callable[[], int],
    *,
    key: str,
    fence: int,
    secret: str,
    logs: Callable[[], str],
) -> None:
    """Drive a fresh local target through the host's authorised fixture.

    The host supplies the named calls, an independent target ledger, and a
    credential canary. Each invocation needs a fresh grant. Authority controls
    use check_tool_authority separately for each method.
    """
    if not secret or effects() or calls():
        raise AssertionError("Use a fresh target and a nonempty test credential.")

    def clean(value: object) -> None:
        if secret in str(value) + repr(value) + logs():
            raise AssertionError("Tool output exposed the test credential.")

    for _ in range(2):
        description = await tool.describe(context)
        clean(description)
        if description != expected or calls():
            raise AssertionError("Description drifted or contacted the target.")
    report = await invoke("submit")
    clean(report)
    if not isinstance(report, Execution) or report.output is None or calls() != ((key, fence),):
        raise AssertionError("Missing result, key or fence at the target.")
    if expected.supports_idempotency:
        clean(await invoke("repeat"))
        if calls() != ((key, fence),) * 2 or effects() != 1:
            raise AssertionError("A replay must leave exactly one effect.")
    receipt = await invoke("readback")
    clean(receipt)
    if not isinstance(receipt, Receipt) or not receipt.evidence:
        raise AssertionError("Expected readback evidence.")
    cases: dict[str, type[Exception] | tuple[type[Exception], ...]] = {
        "ambiguous": ToolOutcomeUnknown,
        "unknown-status": (ToolObservationUnavailable, ToolOutcomeUnknown),
        "unknown-readback": (ToolObservationUnavailable, ToolOutcomeUnknown),
        "deadline": ToolDeadlineExceeded,
    }
    for name in ("cancel", "compensate"):
        if name not in (expected.supported_operations or ()):
            cases[name] = ToolUnsupported
    for name, error in cases.items():
        before = calls()
        try:
            await invoke(name)
        except error as exc:
            clean(exc)
        else:
            raise AssertionError(f"Tool accepted {name}.")
        if name in ("cancel", "compensate", "deadline") and calls() != before:
            raise AssertionError(f"Unexpected transfer during {name}.")
    if any(pair != (key, fence) for pair in calls()):
        raise AssertionError("A transfer lost its key or fence.")
