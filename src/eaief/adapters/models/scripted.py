"""Select an immutable scripted exchange by the exact canonical model request."""

from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Literal

import anyio
from pydantic import Field, JsonValue, ValidationError

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    EAIEFError,
    InvalidValue,
    ObservationUnconfirmed,
    PolicyDenied,
)
from eaief.model import (
    JsonObject,
    ModelChunk,
    ModelInputRecord,
    ModelObservation,
    ModelRequest,
    TokenUsage,
)
from eaief.model.base import Value
from eaief.ports.adapters import Tokenizer
from eaief.ports.source_manifest import byte_address

from ._access import JournalAccess
from .accounting import PriceTable
from .anthropic import messages_request
from .completion import JournalledProvider, ModelFeatures
from .observations import UNKNOWN, CompletionReservation
from .ollama import matches_request
from .openai import chat_request
from .validation import InvalidModelOutput, decode_json, tool_arguments, validate_output


class ScriptExchange(Value):
    request: ModelRequest
    steps: tuple[JsonObject, ...] = Field(min_length=1)


class ScriptRevision(Value):
    revision: int = Field(gt=0)
    exchanges: tuple[ScriptExchange, ...]


class ScriptedExchanges:
    """Index a versioned script once. A missing or ambiguous request has no default answer."""

    def __init__(self, script: ScriptRevision) -> None:
        self.revision = script.revision
        self._replay: deque[tuple[str, ModelObservation, tuple[JsonObject, ...]]] | None = None
        self._steps = {
            digest(entry.request.model_dump(mode="json")): entry.steps for entry in script.exchanges
        }
        if len(self._steps) != len(script.exchanges):
            raise ConfigurationError(
                "A canonical model request appears more than once in this script."
            )

    def match(self, request: ModelRequest) -> tuple[JsonObject, ...]:
        key = digest(request.model_dump(mode="json"))
        if self._replay is not None:
            raise InvalidValue("A recorded exchange requires an authorized observation read.")
        steps = self._steps.get(key)
        if steps is None:
            raise InvalidValue("The model request does not match a scripted exchange.")
        return steps

    async def steps_for(
        self, request: ModelRequest, ctx: RequestContext, access: JournalAccess
    ) -> tuple[JsonObject, ...]:
        if self._replay is None:
            return self.match(request)
        if not self._replay or self._replay[0][0] != digest(request.model_dump(mode="json")):
            raise InvalidValue("The request does not match the next recorded call.")
        item = self._replay[0]
        _, source, steps = item
        if source.tenant != ctx.tenant:
            raise PolicyDenied()
        current = await access.read_observation(ctx, source.id)
        if not self._replay or self._replay[0] is not item or current.digest != source.digest:
            raise InvalidValue("The recorded call changed before replay.")
        self._replay.popleft()
        return steps

    @classmethod
    def replay(
        cls,
        revision: int,
        calls: Iterable[tuple[ModelRequest, ModelInputRecord, ModelObservation]],
    ) -> "ScriptedExchanges":
        """Reproduce confirmed call outcomes in order, including repeated requests.

        Supply authorized reads of the observation and its exact input. Stored aggregate output
        can reproduce final content and accounting, but cannot recover original fragment timing.
        """
        script = cls(ScriptRevision(revision=revision, exchanges=()))
        sequence = deque[tuple[str, ModelObservation, tuple[JsonObject, ...]]]()
        for request, source, seen in calls:
            detail = seen.call
            if (
                detail is None
                or detail.state in ("incomplete", "denied")
                or seen.model != request.model
                or seen.tenant != source.tenant
                or seen.input_record.id != source.id
                or seen.input_record.revision != source.revision
                or seen.input_record.tenant != seen.tenant
                or source.observed_input is None
                or source.context != request.context
                or (
                    request.classification is not None
                    and detail.classification != request.classification
                )
            ):
                raise InvalidValue(
                    "Replay requires the matching input and a recorded provider outcome."
                )
            full = canonical_json(request.model_dump(mode="json"))
            raw = source.observed_input.encode()
            if detail.adapter == "anthropic":
                recorded = decode_json(source.observed_input)
                maximum = recorded.get("max_tokens") if isinstance(recorded, dict) else None
                matches = (
                    type(maximum) is int
                    and maximum > 0
                    and raw == messages_request(request, maximum)
                )
            elif raw == full:
                matches = True
            else:
                logical = chat_request(request)
                matches = raw == logical
                if not matches and detail.adapter == "litellm":
                    native = decode_json(source.observed_input)
                    matches = raw == canonical_json(native) and matches_request(
                        decode_json(logical.decode()), native
                    )
            if not matches or source.input_digest != byte_address(raw):
                raise InvalidValue("The recorded input does not match the supplied request.")
            if detail.state == "completed":
                if seen.output is None:
                    raise InvalidValue("A replayed completion requires recorded output.")
                calls_data: list[JsonValue] = [tool.unpack() for tool in detail.tool_calls]
                step = JsonObject(
                    {
                        "text": seen.output,
                        "tool_calls": calls_data,
                        "prompt_tokens": detail.prompt_tokens.model_dump(mode="json"),
                        "completion_tokens": detail.completion_tokens.model_dump(mode="json"),
                        "reported_model": detail.reported_model,
                    }
                )
            else:
                step = JsonObject({"error": detail.state})
            sequence.append((digest(request.model_dump(mode="json")), seen, (step,)))
        script._replay = sequence
        return script


class _Tool(Value):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: JsonObject | str


class _Step(Value):
    text: str = ""
    delay: float = Field(default=0, ge=0, allow_inf_nan=False)
    error: Literal["failed", "refusal", "cancelled", "timed_out"] | None = None
    prompt_tokens: TokenUsage | None = None
    completion_tokens: TokenUsage | None = None
    reported_model: str | None = Field(default=None, min_length=1)
    tool_calls: tuple[_Tool, ...] = ()


@dataclass
class _ScriptOutput:
    text: str = ""
    visible: str = ""
    model: str | None = None
    prompt: TokenUsage = UNKNOWN
    completion: TokenUsage = UNKNOWN
    tools: list[JsonObject] = field(default_factory=list)
    ids: set[str] = field(default_factory=set)

    def accept(self, step: _Step, request: ModelRequest) -> None:
        self.text += step.text
        self.model = step.reported_model or self.model
        self.prompt = step.prompt_tokens or self.prompt
        self.completion = step.completion_tokens or self.completion
        for tool in step.tool_calls:
            if tool.id in self.ids:
                raise InvalidModelOutput("A scripted tool identifier is repeated.", self.text)
            raw = (
                tool.arguments
                if isinstance(tool.arguments, str)
                else canonical_json(tool.arguments.unpack()).decode()
            )
            args = tool_arguments(request.tools, tool.name, raw)
            self.tools.append(
                JsonObject({"id": tool.id, "name": tool.name, "arguments": args.unpack()})
            )
            self.ids.add(tool.id)


class ScriptedProvider(JournalledProvider[JournalAccess]):
    """Run a versioned local script through the same authorization and observation journal."""

    name = "scripted"

    def __init__(
        self,
        model: str,
        access: JournalAccess,
        clock: Clock,
        prices: PriceTable,
        script: ScriptedExchanges,
        *,
        sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
        tokenizer: Tokenizer | None = None,
        features: ModelFeatures | None = None,
    ) -> None:
        super().__init__(model, access, clock, prices, tokenizer=tokenizer, features=features)
        self.script = script
        self.sleep = sleep
        self.version = f"{self.version}+script.{script.revision}"

    def _input(self, request: ModelRequest) -> bytes:
        return canonical_json(request.model_dump(mode="json"))

    async def _exchange(
        self,
        context: RequestContext,
        request: ModelRequest,
        wire: bytes,
        call: CompletionReservation,
    ) -> ModelChunk:
        chunks = self._stream(context, request, wire, call)
        try:
            return await anext(chunks)
        finally:
            await chunks.aclose()

    async def _stream(
        self,
        context: RequestContext,
        request: ModelRequest,
        wire: bytes,
        call: CompletionReservation,
    ) -> AsyncGenerator[ModelChunk, None]:
        await self.transport.authorize(context, call.classification, reservation=call)
        call.attempted = True
        output = _ScriptOutput()
        seq = 0
        failure: EAIEFError | None = None
        try:
            for raw in await self.script.steps_for(request, context, self.transport):
                step = _Step.model_validate_json(canonical_json(raw.unpack()))
                if step.delay:
                    await self.sleep(step.delay)
                if step.error is not None:
                    await call.finish(
                        "timed_out"
                        if step.error == "timed_out"
                        else "cancelled"
                        if step.error == "cancelled"
                        else "failed",
                        reason=step.error,
                        output=output.visible or None,
                        output_complete=False,
                    )
                    raise DeliveryFailed("The scripted provider ended the call.")
                output.accept(step, request)
                if request.stream and step.text:
                    output.visible += step.text
                    yield ModelChunk(
                        request_id=context.request_id,
                        sequence=seq,
                        text=step.text,
                        final=False,
                        trust="untrusted",
                        validation="unvalidated",
                        observation=call.reference(),
                    )
                    seq += 1
            validate_output(output.text, request.output_schema)
        except (GeneratorExit, anyio.get_cancelled_exc_class()):
            if not call.finishing:
                with anyio.CancelScope(shield=True):
                    await call.finish(
                        "cancelled",
                        reason="cancelled",
                        output=output.visible or None,
                        output_complete=False,
                    )
            raise
        except ObservationUnconfirmed:
            raise
        except EAIEFError as problem:
            failure = problem
        except ValidationError:
            failure = ConfigurationError("The script contains an invalid step.")
        if failure is not None:
            if not call.finishing:
                await call.finish(
                    "failed",
                    reason=failure.code,
                    output=failure.raw_output
                    if isinstance(failure, InvalidModelOutput)
                    else output.visible or None,
                    output_complete=False,
                )
            raise failure
        await call.finish(
            "completed",
            output=output.text,
            reason="tool_calls" if output.tools else "stop",
            reported_model=output.model,
            prompt=output.prompt,
            completion=output.completion,
            tools=tuple(output.tools),
            output_complete=True,
        )
        yield ModelChunk(
            request_id=context.request_id,
            sequence=seq,
            text="" if request.stream else output.text,
            tool_calls=tuple(output.tools),
            final=True,
            trust="untrusted",
            validation="validated",
            observation=call.reference(completed=True),
        )
