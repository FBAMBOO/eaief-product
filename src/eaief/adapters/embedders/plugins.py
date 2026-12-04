"""Installed embedder factories and their public configuration schemas."""

from collections.abc import Mapping
from importlib.metadata import version

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from eaief.adapters.index.embedding import DeterministicEmbedder
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import PluginManifest


class _HashOptions(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    name: str = Field(pattern=r"\S")
    dimension: int = Field(ge=1, le=16000)


class _HashFactory:
    manifest = PluginManifest(
        name="deterministic",
        version=version("eaief"),
        port="Embedder",
        capabilities=("embed",),
        configuration_schema=_HashOptions.model_json_schema(),
    )

    def __call__(self, config: Mapping[str, JsonValue]) -> DeterministicEmbedder:
        try:
            options = _HashOptions.model_validate(dict(config))
        except ValidationError:
            pass
        else:
            return DeterministicEmbedder(options.name, options.dimension)
        raise ConfigurationError("Choose a name and dimension for the deterministic embedder.")


deterministic = _HashFactory()
