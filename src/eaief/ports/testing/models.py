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
    await _check_readback(readback, context, identity, landed, expected_text)


async def check_stream_confirmation(
    provider: ModelProvider,
    context: RequestContext,
    request: ModelRequest,
    readback: Readback,
    *,
    expected_text: str,
    acknowledged: bool,
    landed: bool,
) -> None:
    """A stream without its confirmed final chunk is incomplete, even after visible fragments."""
    if not request.stream or (acknowledged and not landed):
        raise InvalidValue("Supply a streaming request and a consistent terminal write outcome.")
    identity = None
    final = False
    fragments: list[str] = []
    try:
        stream = await provider.complete(context, request)
        if isinstance(stream, ModelChunk):
            raise InvalidValue("The streaming call requires a sequence of chunks.")
        async for chunk in stream:
            ref = chunk.observation
            if (
                final
                or ref is None
                or ref.tenant != context.tenant
                or identity not in (None, ref.id)
                or chunk.sequence != len(fragments)
                or chunk.request_id != context.request_id
                or chunk.trust != "untrusted"
                or chunk.validation != ("validated" if chunk.final else "unvalidated")
                or (not chunk.final and chunk.tool_calls)
            ):
                raise InvalidValue(
                    "The stream has an inconsistent sequence, observation or verdict."
                )
            identity = ref.id
            fragments.append(chunk.text)
            final = chunk.final
    except ObservationUnconfirmed as problem:
        if (
            acknowledged
            or final
            or problem.retryable
            or identity not in (None, problem.observation)
        ):
            raise InvalidValue(
                "An uncertain observation must end the stream without a final chunk."
            ) from None
        identity = problem.observation
    else:
        if not acknowledged or not final or identity is None or "".join(fragments) != expected_text:
            raise InvalidValue("A stream requires a confirmed, final result.")
    await _check_readback(readback, context, identity, landed, expected_text)


async def _check_readback(
    readback: Readback, context: RequestContext, identity: str, landed: bool, expected_text: str
) -> None:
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
