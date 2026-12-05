"""Use LiteLLM's local response representation behind the fixed OpenAI-compatible transport."""

import os
import subprocess
import sys
from importlib.util import find_spec

import anyio
from pydantic import JsonValue

from eaief.adapters.http import HTTPBudget
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import DeliveryFailed
from eaief.model import ModelRequest

from .completion import OpenAIProvider
from .openai import ChatReply, decode_chat


class LiteLLMProvider(OpenAIProvider):
    """Keep SDK initialization, its environment and its model conversion outside the caller."""

    name = "litellm"

    def _unavailable(self) -> str | None:
        if find_spec("litellm") is None:
            return "Install the litellm extra for this provider."
        return None

    async def _convert(
        self, request: ModelRequest, reply: ChatReply, budget: HTTPBudget
    ) -> ChatReply:
        """Verify the observable fields survive the real SDK's local conversion without coercion."""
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
        # Supply only OS loader/temporary-directory settings. The SDK gets no provider credential,
        # proxy, user dotfile, plugin configuration or provider endpoint from the caller.
        env = converter_environment()
        with budget.limit():
            try:
                result = await anyio.run_process(
                    [sys.executable, "-I", "-m", "eaief.adapters.models._litellm_local"],
                    input=payload,
                    env=env,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except OSError:
                result = None
        if result is None or result.returncode:
            raise DeliveryFailed("The local LiteLLM conversion did not confirm the response.")
        return decode_chat(request, reply.chunk.request_id, result.stdout.decode("utf-8"))


def converter_environment() -> dict[str, str]:
    """Give the isolated converter offline settings without inheriting client configuration."""
    env = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG")
        if key in os.environ
    }
    env.update(
        LITELLM_MODE="PRODUCTION",
        LITELLM_OFFLINE_MODE="true",
        LITELLM_LOCAL_MODEL_COST_MAP="True",
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
    )
    return env
