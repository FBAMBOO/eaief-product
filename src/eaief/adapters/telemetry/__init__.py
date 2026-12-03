"""Standard-library structured logging for the telemetry port."""

import logging
from collections.abc import Mapping
from importlib.metadata import version

from pydantic import JsonValue

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import PluginManifest
from eaief.model import TelemetryPoint

_LOG = logging.getLogger("eaief.telemetry")


class LoggingTelemetry:
    """Write the supplied telemetry point without serializing its request context."""

    manifest = PluginManifest(
        name="logging",
        version=version("eaief"),
        port="Telemetry",
        capabilities=("span", "metric", "log"),
        configuration_schema={"type": "object", "additionalProperties": False},
    )

    def __init__(self, config: Mapping[str, JsonValue]) -> None:
        if config:
            raise ConfigurationError("The logging telemetry adapter takes an empty configuration.")

    async def span(self, context: RequestContext, point: TelemetryPoint) -> None:
        _LOG.info("%s", point.model_dump_json(exclude_none=True))

    async def metric(self, context: RequestContext, point: TelemetryPoint) -> None:
        _LOG.info("%s", point.model_dump_json(exclude_none=True))

    async def log(self, context: RequestContext | None, point: TelemetryPoint) -> None:
        _LOG.warning("%s", point.model_dump_json(exclude_none=True))
