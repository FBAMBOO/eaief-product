"""Public conformance rows for journalled completion, using a plug-in author's controlled exchange."""

from collections.abc import Awaitable, Callable

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, ObservationUnconfirmed
from eaief.model import ModelChunk, ModelObservation, ModelRequest
from eaief.ports.adapters import ModelProvider

Readback = Callable[[RequestContext, str], Awaitable[ModelObservation]]


async def check_completion_confirmation(
    provider: ModelProvider,
    context: RequestContext,
    request: ModelRequest,
    readback: Readback,
    *,
    expected_text: str,
    acknowledged: bool,
    landed: bool,
) -> None:
    """The fixture supplies one known response and controls its terminal write independently."""
    if request.stream or (acknowledged and not landed):
        raise InvalidValue(
            "Supply a non-streaming request and a consistent terminal write outcome."
        )
    try:
        result = await provider.complete(context, request)
    except ObservationUnconfirmed as error:
        if (
            acknowledged
            or error.retryable
            or error.problem_details().get("observation") != error.observation
        ):
            raise InvalidValue(
                "The unconfirmed write did not identify a non-retryable call."
            ) from None
        identity = error.observation
    else:
        if (
            not acknowledged
            or not isinstance(result, ModelChunk)
            or not result.final
            or result.observation is None
            or result.text != expected_text
            or result.trust != "untrusted"
            or result.observation.tenant != context.tenant
        ):
            raise InvalidValue("A final completion requires its confirmed observation.")
        identity = result.observation.id
    seen = await readback(context, identity)
    if (
        seen.id != identity
        or seen.tenant != context.tenant
        or seen.call is None
        or seen.egress_decision is None
    ):
        raise InvalidValue("Readback did not return the same governed call.")
    if landed:
        if seen.call.state != "completed" or seen.output != expected_text:
            raise InvalidValue("The confirmed revision must retain the expected completed output.")
    elif (
        seen.call.state != "incomplete"
        or seen.output is not None
        or seen.call.prompt_tokens.basis != "unknown"
        or seen.call.completion_tokens.basis != "unknown"
        or seen.call.cost.amount is not None
    ):
        raise InvalidValue("An unresolved reservation cannot expose output, usage or a charge.")
