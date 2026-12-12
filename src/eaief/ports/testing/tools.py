"""Reusable negative controls for the governed Tool binding convention."""

from collections.abc import Awaitable, Callable, Mapping

from eaief.ports.tool_dispatch import ToolAuthorityError, ToolHandoff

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
