"""Installed provider factories with validated public options and injection of trusted runtime ports."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from importlib.metadata import version
from typing import Generic, TypeVar

import anyio
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from eaief.adapters.embedders.provider import OpenAIEmbedder
from eaief.adapters.models._access import JournalAccess as JournalAccess
from eaief.adapters.models._transport import ProviderPost as ProviderPost
from eaief.adapters.models.accounting import PriceTable
from eaief.adapters.models.anthropic import AnthropicProvider, MessagesOptions
from eaief.adapters.models.completion import ModelFeatures, OpenAIProvider
from eaief.adapters.models.litellm import LiteLLMConverter, LiteLLMProvider
from eaief.adapters.models.scripted import ScriptedExchanges, ScriptedProvider, ScriptRevision
from eaief.kernel.canonical import canonical_json
from eaief.kernel.clock import Clock
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.plugins import PluginManifest
from eaief.ports.adapters import Tokenizer
from eaief.ports.embedding import QueryClassification, SegmentReader


@dataclass(frozen=True)
class ProviderBinding:
    """The composition root owns the tenant destination, store, policy, credential and tariff."""

    access: JournalAccess
    clock: Clock
    prices: PriceTable
    tokenizer: Tokenizer | None = None
    query_classification: QueryClassification | None = None
    segments: SegmentReader | None = None
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep

    litellm_converter: LiteLLMConverter | None = None

    def http(self) -> ProviderPost:
        if not isinstance(self.access, ProviderPost):
            raise ConfigurationError("Bind a configured, guarded HTTP destination.")
        return self.access


class _Options(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    model: str = Field(pattern=r"\S")


class _Chat(_Options):
    features: ModelFeatures = Field(default_factory=ModelFeatures)


class _Messages(_Chat):
    protocol_version: str
    max_tokens: int = Field(ge=1)


class _Script(_Chat):
    script: ScriptRevision


class _Vectors(_Options):
    dimension: int = Field(ge=1, le=16000)


Options = TypeVar("Options", bound=_Options)
Adapter = TypeVar("Adapter")


class _Factory(Generic[Options, Adapter]):
    def __init__(
        self,
        name: str,
        port: str,
        capabilities: tuple[str, ...],
        options: type[Options],
        build: Callable[[Options, ProviderBinding], Adapter],
    ) -> None:
        self.options = options
        self.build = build
        self.manifest = PluginManifest(
            name=name,
            port=port,
            version=version("eaief"),
            capabilities=capabilities,
            configuration_schema=options.model_json_schema(),
        )

    def __call__(self, config: Mapping[str, JsonValue]) -> Callable[[ProviderBinding], Adapter]:
        try:
            validated = self.options.model_validate_json(canonical_json(dict(config)))
        except (ValidationError, InvalidValue):
            pass
        else:
            return lambda binding: self.build(validated, binding)
        raise ConfigurationError("Invalid public provider configuration.")


def _model(options: _Chat, binding: ProviderBinding) -> OpenAIProvider:
    return OpenAIProvider(
        options.model,
        binding.http(),
        binding.clock,
        binding.prices,
        tokenizer=binding.tokenizer,
        features=options.features,
    )


def _litellm(options: _Chat, binding: ProviderBinding) -> LiteLLMProvider:
    return LiteLLMProvider(
        options.model,
        binding.http(),
        binding.clock,
        binding.prices,
        converter=binding.litellm_converter,
        tokenizer=binding.tokenizer,
        features=options.features,
    )


def _messages(options: _Messages, binding: ProviderBinding) -> AnthropicProvider:
    return AnthropicProvider(
        options.model,
        binding.http(),
        binding.clock,
        binding.prices,
        MessagesOptions(options.protocol_version, options.max_tokens),
        tokenizer=binding.tokenizer,
        features=options.features,
    )


def _script(options: _Script, binding: ProviderBinding) -> ScriptedProvider:
    return ScriptedProvider(
        options.model,
        binding.access,
        binding.clock,
        binding.prices,
        ScriptedExchanges(options.script),
        sleep=binding.sleep,
        tokenizer=binding.tokenizer,
        features=options.features,
    )


def _embed(options: _Vectors, binding: ProviderBinding) -> OpenAIEmbedder:
    return OpenAIEmbedder(
        options.model,
        options.dimension,
        binding.http(),
        binding.clock,
        binding.prices,
        query_classification=binding.query_classification,
        segments=binding.segments,
    )


_CHAT_FEATURES = ("completion", "streaming", "structured_output", "tools")
openai_model = _Factory("openai-compatible", "ModelProvider", _CHAT_FEATURES, _Chat, _model)
litellm_model = _Factory("litellm", "ModelProvider", _CHAT_FEATURES, _Chat, _litellm)
anthropic_model = _Factory("anthropic", "ModelProvider", _CHAT_FEATURES, _Messages, _messages)
scripted_model = _Factory("scripted", "ModelProvider", _CHAT_FEATURES, _Script, _script)
openai_embedder = _Factory(
    "openai-compatible", "Embedder", ("embed", "classified_inputs"), _Vectors, _embed
)
