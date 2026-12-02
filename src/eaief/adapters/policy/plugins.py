"""Installed policy factories for the kernel's eaief.policy entry-point group."""

from collections.abc import Mapping
from importlib.metadata import version

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import PluginManifest
from eaief.ports import PolicyEngine

from ..http import Limits
from .builtin import BuiltinEngine
from .cedar import CedarEngine
from .opa import OPAEngine


class _Server(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    url: str
    hosts: list[str]
    allow_http: bool = False
    connect: float = 2
    total: float = 5
    response_bytes: int = 65536


class PolicyFactory:
    """Publish a validated manifest and construct one configured engine on demand."""

    def __init__(self, name: str) -> None:
        self.manifest = PluginManifest(
            name=name,
            version=version("eaief"),
            port="PolicyEngine",
            capabilities=("decide", "explain", "load"),
            configuration_schema=_Server.model_json_schema()
            if name == "opa"
            else {"type": "object", "additionalProperties": False},
        )

    def __call__(self, config: Mapping[str, JsonValue]) -> PolicyEngine:
        clock = SystemClock()
        if self.manifest.name == "opa":
            try:
                server = _Server.model_validate(dict(config))
            except ValidationError:
                raise ConfigurationError("Invalid OPA server configuration.") from None
            return OPAEngine.server(
                clock,
                server.url,
                frozenset(server.hosts),
                Limits(server.connect, server.total, server.response_bytes),
                allow_http=server.allow_http,
            )
        if config:
            raise ConfigurationError("Unknown policy adapter option.")
        return CedarEngine(clock) if self.manifest.name == "cedar" else BuiltinEngine(clock)


builtin = PolicyFactory("builtin")
cedar = PolicyFactory("cedar")
opa = PolicyFactory("opa")
