"""Discover the local workflow engine through its installed entry point."""

from collections.abc import Mapping
from importlib.metadata import version

from pydantic import JsonValue, ValidationError

from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import PluginManifest

from .local import Local, Options


class Factory:
    """Validate configuration before trusted services and stage implementations are bound."""

    manifest = PluginManifest(
        name="local",
        version=version("eaief"),
        port="WorkflowEngine",
        capabilities=("checkpoints", "leases", "signals", "timers", "resume", "cancel"),
        configuration_schema=Options.model_json_schema(),
    )

    def __call__(self, config: Mapping[str, JsonValue]) -> Options:
        try:
            return Options.model_validate(dict(config))
        except ValidationError:
            raise ConfigurationError("Invalid workflow configuration.") from None


local = Factory()
__all__ = ["Local", "local"]
