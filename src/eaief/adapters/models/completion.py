"""Journalled model completions through the governed provider boundary."""

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from importlib.metadata import version
from typing import Generic, Protocol, TypedDict, TypeVar

import anyio

from eaief.adapters.http import HTTPBudget, HTTPTimeout
from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import Clock
from eaief.kernel.context import ControlMode, RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    EAIEFError,
    InvalidValue,
    ObservationUnconfirmed,
    PolicyDenied,
)
from eaief.kernel.ids import IdGenerator
from eaief.kernel.refs import Ref
from eaief.model import (
    AdapterManifest,
    DirectModelInput,
    JsonObject,
    ModelChunk,
    ModelInputRecord,
    ModelMessage,
    ModelObservation,
    ModelRequest,
    TokenUsage,
)
from eaief.model.context import StrategyVersion
from eaief.model.context_wire import wire_parts
from eaief.model.references import ContextRef
from eaief.model.verification import CitationQuestion
from eaief.ports.adapters import Tokenizer
from eaief.ports.context_call import (
    CitationInputReader,
    ContextBudgetAdmission,
    ContextInputReader,
    PreparedContext,
)
from eaief.ports.source_manifest import byte_address

from ._access import JournalAccess
from ._stream_handle import StreamHandle
from ._transport import ProviderPost, StreamAttempt
from .accounting import PriceTable
from .observations import UNKNOWN, CompletionReservation
from .openai import ChatReply, chat_request, decode_chat
from .streaming import ChatStream, event_data
from .validation import InvalidModelOutput


class _InputForm(TypedDict, total=False):
    direct: DirectModelInput
    context: ContextRef
    render_format: StrategyVersion
    input_parts: JsonObject


class _Cancellable(Protocol):
    async def cancel(self) -> None: ...


@dataclass
class _Active:
    scope: anyio.CancelScope
    done: anyio.Event
    completed: bool = False

    async def cancel(self) -> None:
        self.scope.cancel()
        await self.done.wait()
        if self.completed:
            raise InvalidValue("The model call had already completed.")


@dataclass(frozen=True)
class ModelFeatures:
    streaming: bool = True
    structured_output: bool = True
    tools: bool = True


Access = TypeVar("Access", bound=JournalAccess)


class JournalledProvider(Generic[Access], ABC):
    """Own the request identity, input form, reservation, cancellation and authorized readback."""

    name: str

    @abstractmethod
    def _input(self, request: ModelRequest) -> bytes: ...

    @abstractmethod
    async def _exchange(
        self,
        context: RequestContext,
        request: ModelRequest,
        wire: bytes,
        call: CompletionReservation,
    ) -> ModelChunk: ...

    @abstractmethod
    def _stream(
        self,
        context: RequestContext,
        request: ModelRequest,
        wire: bytes,
        call: CompletionReservation,
    ) -> AsyncGenerator[ModelChunk, None]: ...

    def __init__(
        self,
        model: str,
        transport: Access,
        clock: Clock,
        prices: PriceTable,
        *,
        tokenizer: Tokenizer | None = None,
        features: ModelFeatures | None = None,
    ) -> None:
        if not model.strip():
            raise InvalidValue("Configure a model identifier.")
        self.model = model
        self.transport = transport
        self.clock = clock
        self.prices = prices
        self.tokenizer = tokenizer
        self.features = features or ModelFeatures()
        self.version = version("eaief")
        self.ids = IdGenerator(clock)
        self.context_inputs: ContextInputReader | None = None
        self._active: dict[tuple[str, str, str], _Cancellable] = {}

    def _unavailable(self) -> str | None:
        return None

    async def capabilities(self, context: RequestContext) -> AdapterManifest:
        unavailable = self._unavailable()
        return AdapterManifest(
            id=self.ids.new("adp"),
            revision=1,
            tenant=context.tenant,
            created_by=context.principal,
            created_at=self.clock.now(),
            name=self.name,
            version=self.version,
            port="ModelProvider",
            capabilities=()
            if unavailable
            else (
                "completion",
                *(
                    field
                    for field in ("streaming", "structured_output", "tools")
                    if getattr(self.features, field)
                ),
                "local_token_count" if self.tokenizer else "unknown_token_count",
            ),
            control_modes=tuple(ControlMode),
            observable_fields=("input", "output", "reported_model", "reported_usage"),
            limitations=(unavailable,)
            if unavailable
            else ("Provider internals are unobservable.", *self.transport.limitations),
        )

    async def count_tokens(self, context: RequestContext, request: ModelRequest) -> TokenUsage:
        self._supported(request)
        if self.tokenizer is None:
            return UNKNOWN
        return await self.tokenizer.count(context, self._input(request).decode())

    def _supported(self, request: ModelRequest) -> None:
        if unavailable := self._unavailable():
            raise ConfigurationError(unavailable)
        if request.model != self.model:
            raise InvalidValue("This adapter requires its configured model.")
        if (
            (request.stream and not self.features.streaming)
            or (request.output_schema is not None and not self.features.structured_output)
            or (request.tools and not self.features.tools)
        ):
            raise InvalidValue("The configured model does not support the requested feature.")

    async def complete(
        self, context: RequestContext, request: ModelRequest
    ) -> ModelChunk | AsyncIterator[ModelChunk]:
        if request.context is not None:
            raise InvalidValue("Redeem a stored package at the context completion entry point.")
        return await self._complete(context, request)

    async def complete_context(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        adapter: Ref,
        package: Ref,
        *,
        stream: bool = False,
        reserve_budget: ContextBudgetAdmission | None = None,
    ) -> ModelChunk | AsyncIterator[ModelChunk]:
        if self.context_inputs is None:
            raise ConfigurationError("Configure the governed context input reader.")
        prepared = await self.context_inputs.prepare_context(
            ctx, task, stage, adapter, package, self.transport.destination, self.model
        )
        request = ModelRequest(
            model=self.model,
            messages=(ModelMessage(role="user", content=prepared.text),),
            stream=stream,
            context=package,
            classification=prepared.classification,
            output_schema=prepared.output_schema,
        )
        return await self._complete(ctx, request, prepared, reserve_budget)

    async def complete_citation(
        self,
        ctx: RequestContext,
        task: Ref,
        stage: str,
        adapter: Ref,
        package: Ref,
        question: CitationQuestion,
        *,
        reserve_budget: ContextBudgetAdmission,
    ) -> ModelChunk:
        if not isinstance(self.context_inputs, CitationInputReader) or not callable(reserve_budget):
            raise ConfigurationError(
                "Citation verification needs governed input and budget admission."
            )
        prepared = await self.context_inputs.prepare_citation(
            ctx, task, stage, adapter, package, self.transport.destination, self.model, question
        )
        request = ModelRequest(
            model=self.model,
            messages=(ModelMessage(role="user", content=prepared.text),),
            stream=False,
            context=package,
            classification=prepared.classification,
            output_schema=prepared.output_schema,
        )
        result = await self._complete(ctx, request, prepared, reserve_budget)
        if not isinstance(result, ModelChunk) or not result.final or result.observation is None:
            raise DeliveryFailed("A verifier requires a terminal journalled model response.")
        return result

    async def _complete(
        self,
        context: RequestContext,
        request: ModelRequest,
        prepared: PreparedContext | None = None,
        reserve_budget: ContextBudgetAdmission | None = None,
    ) -> ModelChunk | AsyncIterator[ModelChunk]:
        self._supported(request)
        wire = self._input(request)
        classification = request.classification
        now = self.clock.now()
        form: _InputForm
        if prepared is not None and request.context is not None:
            form = {
                "context": request.context,
                "render_format": prepared.format,
                "input_parts": wire_parts(wire, prepared.text),
            }
        else:
            form = {"direct": DirectModelInput(operation="completion")}
        record = ModelInputRecord(
            id=self.ids.new("inp"),
            revision=1,
            tenant=context.tenant,
            created_by=context.principal,
            created_at=now,
            observed_at=now,
            observed_input=None if prepared else wire.decode(),
            input_digest=byte_address(wire),
            unobservable=(),
            **form,
        )
        call = CompletionReservation(
            self.transport.store,
            self.clock,
            self.prices,
            context,
            self.ids.new("obs"),
            self.model,
            self.name,
            self.version,
            classification,
            record,
            ids=self.ids,
            verify_input=prepared.verify if prepared else None,
            reserve_budget=reserve_budget,
            context_text=prepared.text if prepared else None,
        )
        key = (context.tenant, context.principal, context.request_id)
        if request.stream:

            def start() -> None:
                if key in self._active:
                    raise InvalidValue(
                        "The caller already has an active call with this request identity."
                    )
                self._active[key] = handle

            def release() -> None:
                del self._active[key]

            handle = StreamHandle(self._stream(context, request, wire, call), start, release)
            return handle
        if key in self._active:
            raise InvalidValue("The caller already has an active call with this request identity.")
        active = _Active(anyio.CancelScope(), anyio.Event())
        self._active[key] = active
        try:
            with active.scope:
                try:
                    chunk = await self._exchange(context, request, wire, call)
                    active.completed = True
                    return chunk
                except anyio.get_cancelled_exc_class():
                    if call.ready and not call.finishing:
                        with anyio.CancelScope(shield=True):
                            await call.finish("cancelled", reason="cancelled")
                    raise
            raise DeliveryFailed("The model request was cancelled.")
        finally:
            del self._active[key]
            active.done.set()

    async def readback(self, context: RequestContext, observation_id: str) -> ModelObservation:
        return await self.transport.read_observation(context, observation_id)

    async def cancel(self, context: RequestContext, request_id: str) -> None:
        active = self._active.get((context.tenant, context.principal, request_id))
        if active is None:
            raise InvalidValue("No active call is available to cancel.")
        await active.cancel()


class ModelStream(Protocol):
    text: str
    emitted: int

    def receive(self, raw: str, attempt: StreamAttempt) -> str: ...
    def result(self, request: ModelRequest, request_id: str) -> ChatReply: ...


def _check_reply(attempt: StreamAttempt, result: ChatReply) -> None:
    attempt.checked_text(result.chunk.text)
    for tool in result.chunk.tool_calls:
        attempt.checked(canonical_json(tool.unpack()))
    if result.reported_model is not None:
        attempt.checked_text(result.reported_model)


class HTTPModelProvider(JournalledProvider[ProviderPost], ABC):
    """Call the configured endpoint and release final output after its journal commit."""

    messages_version: str | None = None

    _decode = staticmethod(decode_chat)

    @abstractmethod
    def _new_stream(self) -> ModelStream: ...

    async def _request_wire(
        self, wire: bytes, call: CompletionReservation, budget: HTTPBudget
    ) -> bytes:
        return wire

    async def _reply(
        self, request: ModelRequest, request_id: str, raw: str, budget: HTTPBudget
    ) -> ChatReply:
        return self._decode(request, request_id, raw)

    async def _frames(self, attempt: StreamAttempt, budget: HTTPBudget) -> AsyncIterator[str]:
        media = attempt.response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if media != "text/event-stream":
            raise DeliveryFailed("Expected an event stream from the provider.")
        async for frame in event_data(attempt.response.body):
            yield frame

    async def _exchange(
        self,
        context: RequestContext,
        request: ModelRequest,
        wire: bytes,
        call: CompletionReservation,
    ) -> ModelChunk:
        budget = self.transport.budget()
        attempt: StreamAttempt | None = None
        status = None
        failure: EAIEFError | None = None
        try:
            wire = await self._request_wire(wire, call, budget)
            async with self.transport.stream(
                context,
                call.classification,
                wire,
                reservation=call,
                messages_version=self.messages_version,
                budget=budget,
            ) as attempt:
                status = attempt.response.status
                if not 200 <= status < 300:
                    raise DeliveryFailed("The model provider refused the request.")
                data = await attempt.read_body()
            try:
                raw = data.decode("utf-8")
            except UnicodeDecodeError:
                raw = None
            if raw is None:
                raise DeliveryFailed("The model provider returned invalid text.")
            result = await self._reply(request, context.request_id, raw, budget)
            _check_reply(attempt, result)
        except (ObservationUnconfirmed, PolicyDenied):
            raise
        except HTTPTimeout as timeout:
            if call.ready:
                await call.finish("timed_out", reason=timeout.phase, status=status)
            failure = DeliveryFailed("The model request timed out.")
        except EAIEFError as problem:
            failure = attempt.checked_failure(problem) if attempt is not None else problem
        except Exception:
            failure = DeliveryFailed("HTTP exchange failed.")
        if failure is not None:
            if call.ready and not call.finishing:
                await call.finish(
                    "failed",
                    reason=failure.code,
                    status=status,
                    output=failure.raw_output if isinstance(failure, InvalidModelOutput) else None,
                )
            raise failure
        await call.finish(
            "completed",
            output=result.chunk.text,
            reason=result.finish_reason,
            reported_model=result.reported_model,
            prompt=result.prompt_tokens,
            completion=result.completion_tokens,
            tools=result.chunk.tool_calls,
            unpriced_usage=result.unpriced_usage,
            status=status,
        )
        return ModelChunk(
            request_id=context.request_id,
            sequence=0,
            text=result.chunk.text,
            tool_calls=result.chunk.tool_calls,
            final=True,
            trust="untrusted",
            observation=call.reference(completed=True),
        )

    async def _stream(
        self,
        context: RequestContext,
        request: ModelRequest,
        wire: bytes,
        call: CompletionReservation,
    ) -> AsyncGenerator[ModelChunk, None]:
        parsed = self._new_stream()
        sequence = 0
        budget = self.transport.budget()
        attempt: StreamAttempt | None = None
        status = None
        failure: EAIEFError | None = None
        try:
            wire = await self._request_wire(wire, call, budget)
            async with self.transport.stream(
                context,
                call.classification,
                wire,
                reservation=call,
                messages_version=self.messages_version,
                budget=budget,
            ) as attempt:
                status = attempt.response.status
                if not 200 <= status < 300:
                    raise DeliveryFailed("The model provider refused the request.")
                async for raw in self._frames(attempt, budget):
                    part = parsed.receive(raw, attempt)
                    if part:
                        yield ModelChunk(
                            request_id=context.request_id,
                            sequence=sequence,
                            text=part,
                            final=False,
                            trust="untrusted",
                            validation="unvalidated",
                            observation=call.reference(),
                        )
                        sequence += 1
                result = parsed.result(request, context.request_id)
                _check_reply(attempt, result)
        except (GeneratorExit, anyio.get_cancelled_exc_class()):
            if call.ready and not call.finishing:
                with anyio.CancelScope(shield=True):
                    await call.finish(
                        "cancelled",
                        reason="cancelled",
                        status=status,
                        output=parsed.text[: parsed.emitted] or None,
                        output_complete=False,
                    )
            raise
        except (ObservationUnconfirmed, PolicyDenied):
            raise
        except HTTPTimeout as timeout:
            if call.ready:
                await call.finish(
                    "timed_out",
                    reason=timeout.phase,
                    status=status,
                    output=parsed.text[: parsed.emitted] or None,
                    output_complete=False,
                )
            failure = DeliveryFailed("The model stream timed out.")
        except EAIEFError as problem:
            failure = attempt.checked_failure(problem) if attempt is not None else problem
        except Exception:
            failure = DeliveryFailed("The provider event stream was interrupted.")
        if failure is not None:
            if call.ready and not call.finishing:
                await call.finish(
                    "failed",
                    reason=failure.code,
                    status=status,
                    output=failure.raw_output
                    if isinstance(failure, InvalidModelOutput)
                    else parsed.text[: parsed.emitted] or None,
                    output_complete=False,
                )
            raise failure
        await call.finish(
            "completed",
            output=result.chunk.text,
            reason=result.finish_reason,
            reported_model=result.reported_model,
            prompt=result.prompt_tokens,
            completion=result.completion_tokens,
            tools=result.chunk.tool_calls,
            unpriced_usage=result.unpriced_usage,
            status=status,
            output_complete=True,
        )
        yield ModelChunk(
            request_id=context.request_id,
            sequence=sequence,
            text=parsed.text[parsed.emitted :],
            tool_calls=result.chunk.tool_calls,
            final=True,
            trust="untrusted",
            validation="validated",
            observation=call.reference(completed=True),
        )


class OpenAIProvider(HTTPModelProvider):
    """Use the OpenAI-compatible Chat Completions protocol."""

    name = "openai-compatible"
    _input = staticmethod(chat_request)
    _decode = staticmethod(decode_chat)
    _new_stream = staticmethod(ChatStream)
