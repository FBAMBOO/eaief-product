"""Public conformance rows for journalled completion, using a plug-in author's controlled exchange."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import EAIEFError, InvalidValue, ObservationUnconfirmed, PolicyDenied
from eaief.model import ModelChunk, ModelObservation, ModelRequest, ObservationCost, TokenUsage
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


def check_accounting(
    observation: ModelObservation,
    *,
    prompt: TokenUsage,
    completion: TokenUsage,
    cost: ObservationCost,
) -> None:
    """Compare a confirmed readback with counts and a charge derived from the fixture."""
    call = observation.call
    if (
        call is None
        or call.state != "completed"
        or call.prompt_tokens != prompt
        or call.completion_tokens != completion
        or call.cost != cost
    ):
        raise InvalidValue("The completed observation's accounting differs from the fixture.")


async def check_egress(
    provider: ModelProvider,
    context: RequestContext,
    request: ModelRequest,
    observed_network: Callable[[], tuple[int, int]],
    *,
    permitted: bool,
    networked: bool,
    expected_text: str,
) -> None:
    """Compare independent resolver and connection counters with the public delivery."""
    before = observed_network()
    parts = []
    try:
        result = await provider.complete(context, request)
        if isinstance(result, ModelChunk):
            parts.append(result)
        else:
            async for chunk in result:
                parts.append(chunk)
    except PolicyDenied:
        if permitted or parts:
            raise InvalidValue("A permitted call failed or a denied call leaked content.") from None
    else:
        if (
            not permitted
            or not parts
            or not parts[-1].final
            or any(p.final for p in parts[:-1])
            or any(p.trust != "untrusted" for p in parts)
            or "".join(p.text for p in parts) != expected_text
        ):
            raise InvalidValue("The provider did not deliver the expected governed result.")
    after = observed_network()
    attempts = int(permitted and networked)
    if after != (before[0] + attempts, before[1] + attempts):
        raise InvalidValue("The name-resolution and connection counts disagree with the decision.")


async def check_invalid_output(
    provider: ModelProvider,
    context: RequestContext,
    request: ModelRequest,
    observation: Callable[[], Awaitable[ModelObservation]],
    *,
    expected_raw: str,
) -> None:
    """Exercise a fixture whose declared schema or tool arguments reject its unchanged output."""
    try:
        result = await provider.complete(context, request)
        if isinstance(result, ModelChunk):
            raise InvalidValue("The provider delivered invalid output.")
        async for chunk in result:
            if chunk.final or chunk.validation != "unvalidated" or chunk.tool_calls:
                raise InvalidValue("The provider released an invalid result or tool call.")
    except EAIEFError as error:
        if error.code != "invalid-model-output":
            raise InvalidValue("Expected an explicit local output validation error.") from None
    else:
        raise InvalidValue("The response ended without its expected validation refusal.")
    seen = await observation()
    if seen.call is None or seen.call.state != "failed" or seen.output != expected_raw:
        raise InvalidValue("The failed observation must retain the exact rejected model output.")


async def check_cancellation(
    provider: ModelProvider,
    context: RequestContext,
    request: ModelRequest,
    suspended: Callable[[], Awaitable[None]],
    resources: Callable[[], tuple[int, int, int]],
    observation: Callable[[], Awaitable[ModelObservation]],
    *,
    running: Callable[[Callable[[], Awaitable[None]]], AbstractAsyncContextManager[None]],
) -> None:
    """The fixture runs the consumer as a child and joins it on leaving its context."""
    before = resources()
    delivered = []

    async def consume() -> None:
        try:
            result = await provider.complete(context, request)
            if isinstance(result, ModelChunk):
                delivered.append(result)
            else:
                async for chunk in result:
                    delivered.append(chunk)
        except EAIEFError:
            pass

    async with running(consume):
        await suspended()
        await provider.cancel(context, context.request_id)
    seen = await observation()
    if (
        resources() != before
        or any(chunk.final for chunk in delivered)
        or seen.call is None
        or seen.call.state != "cancelled"
        or seen.call.output_complete is True
    ):
        raise InvalidValue("Cancellation left outstanding resources or a successful result.")
