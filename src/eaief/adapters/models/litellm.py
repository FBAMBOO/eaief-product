"""Convert governed OpenAI-compatible replies with the pinned, offline LiteLLM response type."""

import math
import os
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from importlib.util import find_spec
from pathlib import Path

import anyio
from anyio.abc import ByteSendStream, Process
from anyio.streams.buffered import BufferedByteReceiveStream
from pydantic import JsonValue

from eaief.adapters.http import ANYIO_CLOCK, DeadlineClock, HTTPBudget
from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import Clock
from eaief.kernel.errors import ConfigurationError, DeliveryFailed
from eaief.model import ModelRequest
from eaief.ports.adapters import Tokenizer

from ._transport import ProviderPost
from .accounting import PriceTable
from .completion import ModelFeatures, OpenAIProvider
from .openai import ChatReply, decode_chat


def converter_environment(work: Path) -> dict[str, str]:
    """The worker receives offline settings and a parent-owned disposable home directory."""
    env = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG")
        if key in os.environ
    }
    home = str(work)
    env.update(
        HOME=home,
        USERPROFILE=home,
        XDG_CACHE_HOME=home,
        TIKTOKEN_CACHE_DIR=home,
        LITELLM_MODE="PRODUCTION",
        LITELLM_OFFLINE_MODE="true",
        LITELLM_LOCAL_MODEL_COST_MAP="True",
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
    )
    return env


class LiteLLMConverter:
    """One explicitly owned SDK process. Complete response frames cannot cross callers."""

    def __init__(
        self, process: Process, stdin: ByteSendStream, reader: BufferedByteReceiveStream
    ) -> None:
        self.process = process
        self._write = stdin
        self._read = reader
        self._lock = anyio.Lock()
        self._closed = False

    async def close(self) -> None:
        with anyio.CancelScope(shield=True):
            if not self._closed:
                self._closed = True
                if self.process.returncode is None:
                    with suppress(ProcessLookupError):
                        self.process.kill()
                await self.process.aclose()

    async def convert(self, payload: bytes) -> str:
        async with self._lock:
            if self._closed:
                raise DeliveryFailed("The local LiteLLM converter is closed.")
            try:
                await self._write.send(payload + b"\n")
                # The worker projects onto the supplied JSON shape, without SDK-added fields.
                raw = await self._read.receive_until(b"\n", max(1024, len(payload) * 4))
                return raw.decode("utf-8")
            except anyio.get_cancelled_exc_class():
                # The next caller must never receive an interrupted caller's outstanding frame.
                await self.close()
                raise
            except (
                OSError,
                ValueError,
                anyio.BrokenResourceError,
                anyio.ClosedResourceError,
                anyio.EndOfStream,
                anyio.IncompleteRead,
                anyio.DelimiterNotFound,
            ):
                await self.close()
        raise DeliveryFailed("The local LiteLLM conversion did not confirm the response.")


@asynccontextmanager
async def prepare_litellm(
    startup_timeout: float, *, clock: DeadlineClock = ANYIO_CLOCK
) -> AsyncIterator[LiteLLMConverter]:
    """Initialize the installed SDK once, with no provider input, destination or credential."""
    if not math.isfinite(startup_timeout) or startup_timeout <= 0:
        raise ConfigurationError("Configure a finite, positive LiteLLM startup timeout.")
    if find_spec("litellm") is None:
        raise ConfigurationError("Install the litellm extra for this provider.")
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        converter = None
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
                converter = LiteLLMConverter(process, process.stdin, reader)
                ready = False
                try:
                    ready = await reader.receive_until(b"\n", 16) == b"ready"
                except (anyio.EndOfStream, anyio.IncompleteRead, anyio.DelimiterNotFound):
                    pass
                if not ready:
                    raise DeliveryFailed("The offline LiteLLM converter did not start.")
            yield converter
        finally:
            if converter is not None:
                await converter.close()


class LiteLLMProvider(OpenAIProvider):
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
        return None

    async def _convert(
        self, request: ModelRequest, reply: ChatReply, budget: HTTPBudget
    ) -> ChatReply:
        message: dict[str, JsonValue] = {"role": "assistant", "content": reply.chunk.text}
        if reply.chunk.tool_calls:
            calls: list[JsonValue] = []
            for tool in reply.chunk.tool_calls:
                item = tool.unpack()
                calls.append(
                    {
                        "type": "function",
                        "id": item["id"],
                        "function": {
                            "name": item["name"],
                            "arguments": canonical_json(item["arguments"]).decode(),
                        },
                    }
                )
            message["tool_calls"] = calls
        data: dict[str, JsonValue] = {
            "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": reply.finish_reason, "message": message}],
        }
        if reply.reported_model is not None:
            data["model"] = reply.reported_model
        usage: dict[str, JsonValue] = {}
        if reply.prompt_tokens.count is not None:
            usage["prompt_tokens"] = reply.prompt_tokens.count
        if reply.completion_tokens.count is not None:
            usage["completion_tokens"] = reply.completion_tokens.count
        if usage:
            data["usage"] = usage
        payload = canonical_json(data)
        with budget.limit():
            if self.converter is None:
                async with prepare_litellm(
                    self.transport._http.limits.total, clock=budget.clock
                ) as converter:
                    raw = await converter.convert(payload)
            else:
                raw = await self.converter.convert(payload)
        return decode_chat(request, reply.chunk.request_id, raw)
