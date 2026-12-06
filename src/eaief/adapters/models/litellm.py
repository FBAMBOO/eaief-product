"""Translate native Ollama chat through the pinned, offline SDK and the governed HTTP client."""

import math
import os
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass, field
from importlib.util import find_spec
from pathlib import Path

import anyio
from anyio.abc import ByteSendStream, Process, TaskGroup
from anyio.streams.buffered import BufferedByteReceiveStream
from pydantic import JsonValue

from eaief.adapters.http import ANYIO_CLOCK, DeadlineClock, HTTPBudget
from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, DeliveryFailed
from eaief.model import ModelInputRecord, ModelRequest, TokenUsage
from eaief.ports.adapters import Tokenizer
from eaief.ports.source_manifest import byte_address

from ._transport import ProviderPost, StreamAttempt
from .accounting import PriceTable
from .completion import HTTPModelProvider, ModelFeatures
from .observations import UNKNOWN, CompletionReservation
from .ollama import matches_request
from .openai import ChatReply, chat_request, decode_chat, reported_tokens
from .streaming import ChatStream
from .validation import InvalidModelOutput, decode_json


def converter_environment(work: Path) -> dict[str, str]:
    """The worker receives offline settings and a parent-owned disposable home directory."""
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "LANG") if key in os.environ}
    home = str(work)
    env.update(
        HOME=home,
        USERPROFILE=home,
        TMPDIR=home,
        TMP=home,
        TEMP=home,
        HF_HOME=home,
        XDG_CACHE_HOME=home,
        TIKTOKEN_CACHE_DIR=home,
        LITELLM_MODE="PRODUCTION",
        LITELLM_OFFLINE_MODE="true",
        LITELLM_LOCAL_MODEL_COST_MAP="True",
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
    )
    return env


class TranslatorUnavailable(DeliveryFailed):
    """The prepared protocol translator cannot service another frame."""

    code = "translator-unavailable"
    title = "Model translator unavailable"

    def __init__(self) -> None:
        super().__init__("The offline LiteLLM translator is unavailable. Prepare a replacement.")


@dataclass
class _Conversion:
    ready: anyio.Event = field(default_factory=anyio.Event)
    value: str | None = None


class LiteLLMConverter:
    """The prepared worker owns each pipe exchange independently of the waiting caller."""

    def __init__(
        self,
        process: Process,
        stdin: ByteSendStream,
        reader: BufferedByteReceiveStream,
        group: TaskGroup,
        frame_timeout: float,
        clock: DeadlineClock,
    ) -> None:
        self.process = process
        self._write = stdin
        self._read = reader
        self._group = group
        self._frame_timeout = frame_timeout
        self._clock = clock
        self._slot = anyio.Semaphore(1)
        self._closed = False

    @property
    def available(self) -> bool:
        return not self._closed and self.process.returncode is None

    async def close(self) -> None:
        with anyio.CancelScope(shield=True):
            if not self._closed:
                self._closed = True
                if self.process.returncode is None:
                    with suppress(ProcessLookupError):
                        self.process.kill()
                await self.process.aclose()

    async def _exchange(self, payload: bytes, call: _Conversion) -> None:
        try:
            with HTTPBudget(self._frame_timeout, self._clock).limit():
                await self._write.send(payload + b"\n")
                raw = await self._read.receive_until(b"\n", max(4096, len(payload) * 8))
                call.value = raw.decode("utf-8")
        except (
            OSError,
            ValueError,
            anyio.BrokenResourceError,
            anyio.ClosedResourceError,
            anyio.EndOfStream,
            anyio.IncompleteRead,
            anyio.DelimiterNotFound,
        ):
            call.value = None
            await self.close()
        finally:
            call.ready.set()
            self._slot.release()

    async def convert(self, payload: bytes) -> str:
        # The worker's task owns the slot until one complete reply has been drained.
        await self._slot.acquire()
        if not self.available:
            self._slot.release()
            raise TranslatorUnavailable()
        call = _Conversion()
        self._group.start_soon(self._exchange, payload, call)
        await call.ready.wait()
        if call.value is None:
            raise TranslatorUnavailable()
        return call.value


@asynccontextmanager
async def prepare_litellm(
    startup_timeout: float,
    *,
    frame_timeout: float | None = None,
    clock: DeadlineClock = ANYIO_CLOCK,
) -> AsyncIterator[LiteLLMConverter]:
    """Initialize the installed SDK once, with no provider input, destination or credential."""
    if not math.isfinite(startup_timeout) or startup_timeout <= 0:
        raise ConfigurationError("Configure a finite, positive LiteLLM startup timeout.")
    if frame_timeout is None:
        frame_timeout = startup_timeout
    if not math.isfinite(frame_timeout) or frame_timeout <= 0:
        raise ConfigurationError("Configure a finite, positive LiteLLM frame timeout.")
    if find_spec("litellm") is None:
        raise ConfigurationError("Install the litellm extra for this provider.")
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        converter = None
        owner = AsyncExitStack()
        group = await owner.enter_async_context(anyio.create_task_group())
        try:
            with HTTPBudget(startup_timeout, clock).limit():
                try:
                    process = await anyio.open_process(
                        [
                            sys.executable,
                            "-I",
                            "-m",
                            "eaief.adapters.models._litellm_local",
                            "--serve",
                        ],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        cwd=work,
                        env=converter_environment(work),
                    )
                except OSError:
                    process = None
                if process is None:
                    raise DeliveryFailed("The offline LiteLLM converter did not start.")
                assert process.stdin is not None and process.stdout is not None
                reader = BufferedByteReceiveStream(process.stdout)
                converter = LiteLLMConverter(
                    process, process.stdin, reader, group, frame_timeout, clock
                )
                ready = False
                try:
                    ready = await reader.receive_until(b"\n", 16) == b"ready"
                except (anyio.EndOfStream, anyio.IncompleteRead, anyio.DelimiterNotFound):
                    pass
                if not ready:
                    raise DeliveryFailed("The offline LiteLLM converter did not start.")
            yield converter
        finally:
            try:
                if converter is not None:
                    await converter.close()
            finally:
                group.cancel_scope.cancel()
                # Caller exceptions keep their original public type outside the owner group.
                await owner.aclose()


class LiteLLMProvider(HTTPModelProvider):
    """Use LiteLLM's native Ollama translation with one EAIEF transport attempt per request."""

    _input = staticmethod(chat_request)
    _new_stream = staticmethod(ChatStream)

    name = "litellm"

    def __init__(
        self,
        model: str,
        transport: ProviderPost,
        clock: Clock,
        prices: PriceTable,
        *,
        converter: LiteLLMConverter | None = None,
        tokenizer: Tokenizer | None = None,
        features: ModelFeatures | None = None,
    ) -> None:
        super().__init__(model, transport, clock, prices, tokenizer=tokenizer, features=features)
        self.converter = converter

    def _unavailable(self) -> str | None:
        if find_spec("litellm") is None:
            return "Install the litellm extra for this provider."
        if self.converter is None:
            return "Prepare and bind the offline LiteLLM translator at application startup."
        if not self.converter.available:
            return str(TranslatorUnavailable())
        return None

    def _supported(self, request: ModelRequest) -> None:
        if self.converter is not None and not self.converter.available:
            raise TranslatorUnavailable()
        super()._supported(request)

    async def _translate(
        self, operation: str, data: JsonValue, budget: HTTPBudget, state: JsonValue = None
    ) -> dict[str, JsonValue]:
        if self.converter is None:
            raise ConfigurationError("Prepare the LiteLLM translator before making calls.")
        command = canonical_json({"operation": operation, "data": data, "state": state})
        with budget.limit():
            result = decode_json(await self.converter.convert(command))
        if not isinstance(result, dict) or not isinstance(result.get("value"), dict):
            raise DeliveryFailed("The offline native protocol translation failed.")
        return result

    async def _wire(self, wire: bytes, budget: HTTPBudget) -> bytes:
        logical = decode_json(wire.decode())
        result = await self._translate("request", logical, budget)
        if not matches_request(logical, result["value"]):
            raise DeliveryFailed("The native translation changed a requested field.")
        return canonical_json(result["value"])

    async def _request_wire(
        self, wire: bytes, call: CompletionReservation, budget: HTTPBudget
    ) -> bytes:
        native = await self._wire(wire, budget)
        fields = call.input_record.model_dump(mode="json", exclude={"digest"})
        if call.context_text is None:
            fields["observed_input"] = native.decode()
        else:
            from eaief.model.context_wire import wire_parts

            fields["input_parts"] = wire_parts(native, call.context_text).unpack()
        fields["input_digest"] = byte_address(native)
        call.input_record = ModelInputRecord.model_validate_json(canonical_json(fields))
        return native

    async def count_tokens(self, context: RequestContext, request: ModelRequest) -> TokenUsage:
        self._supported(request)
        if self.tokenizer is None:
            return UNKNOWN
        budget = self.transport.budget()
        wire = await self._wire(self._input(request), budget)
        return await self.tokenizer.count(context, wire.decode())

    async def _frame(
        self, raw: str, state: JsonValue, budget: HTTPBudget
    ) -> tuple[dict[str, JsonValue], JsonValue, bool]:
        data = decode_json(raw)
        if not isinstance(data, dict) or "error" in data or type(data.get("done")) is not bool:
            raise InvalidModelOutput(
                "Expected a native Ollama message with a completion flag.", raw
            )
        final = data["done"] is True
        model, message = data.get("model"), data.get("message")
        if (
            not isinstance(model, str)
            or not model.strip()
            or not isinstance(message, dict)
            or message.get("role") != "assistant"
            or not isinstance(message.get("content"), str)
        ):
            raise InvalidModelOutput("Invalid native Ollama assistant message.", raw)
        if (final and data.get("done_reason") != "stop") or (
            not final and data.get("done_reason") is not None
        ):
            raise InvalidModelOutput("Ollama did not report a supported finish reason.", raw)
        tools = message.get("tool_calls", [])
        if not isinstance(tools, list):
            raise InvalidModelOutput("Expected native tool calls in an array.", raw)
        for tool in tools:
            function = tool.get("function") if isinstance(tool, dict) else None
            if (
                not isinstance(tool, dict)
                or ("id" in tool and (not isinstance(tool["id"], str) or not tool["id"].strip()))
                or not isinstance(function, dict)
                or not isinstance(function.get("name"), str)
                or not isinstance(function.get("arguments"), dict)
            ):
                raise InvalidModelOutput(
                    "Native tool calls require a name and an argument object.", raw
                )
        prompt = reported_tokens(data.get("prompt_eval_count"), raw)
        output = reported_tokens(data.get("eval_count"), raw)
        result = await self._translate("frame", data, budget, state)
        chunk = result["value"]
        if not isinstance(chunk, dict) or chunk.get("model") != model:
            raise DeliveryFailed("The offline translation lost the reported model.")
        if not isinstance(result.get("state"), list):
            raise DeliveryFailed("The offline translation lost its stream position.")
        if final:
            # Keep each count's provenance, including a missing sibling. SDK defaults are unobservable.
            chunk["usage"] = {"prompt_tokens": prompt.count, "completion_tokens": output.count}
        return chunk, result["state"], final

    async def _reply(
        self, request: ModelRequest, request_id: str, raw: str, budget: HTTPBudget
    ) -> ChatReply:
        chunk, _, final = await self._frame(raw, [], budget)
        if not final:
            raise InvalidModelOutput("The native completion is incomplete.", raw)
        choices = chunk.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise DeliveryFailed("The native translation did not produce one choice.")
        choice = choices[0]
        delta = choice.get("delta")
        if not isinstance(delta, dict) or not isinstance(choice.get("finish_reason"), str):
            raise DeliveryFailed("The native translation did not confirm the final message.")
        message: dict[str, JsonValue] = {"role": "assistant", "content": "", **delta}
        normalized: dict[str, JsonValue] = {
            "object": "chat.completion",
            "model": chunk["model"],
            "usage": chunk.get("usage"),
            "choices": [{"index": 0, "message": message, "finish_reason": choice["finish_reason"]}],
        }
        return decode_chat(request, request_id, canonical_json(normalized).decode())

    async def _frames(self, attempt: StreamAttempt, budget: HTTPBudget) -> AsyncIterator[str]:
        media = attempt.response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if media != "application/x-ndjson":
            raise DeliveryFailed("Expected native Ollama newline-delimited JSON.")
        state: JsonValue = []
        pending = bytearray()
        async for _, piece in attempt.response.body:
            pending.extend(piece)
            while (end := pending.find(b"\n")) >= 0:
                raw = bytes(pending[:end]).decode("utf-8").strip()
                del pending[: end + 1]
                if not raw:
                    continue
                attempt.checked(raw)
                chunk, state, final = await self._frame(raw, state, budget)
                yield canonical_json(chunk).decode()
                if final:
                    yield "[DONE]"
        if pending.strip():
            raise DeliveryFailed("The native stream ended inside a JSON record.")
