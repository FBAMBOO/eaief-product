"""Trusted installation factories, independent of command and plan data."""

from collections.abc import Mapping
from importlib.metadata import entry_points, version
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import PluginManifest
from eaief.model import Capability, JsonObject

from .base import BoundTool, PythonTool
from .http import HTTPTool
from .mcp import MCPTool
from .sql import SQLTool


class Options(BaseModel):
    """Reject unknown installation fields and require a concrete capability revision."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    descriptor: Capability


class Web(Options):
    """Require fixed operation endpoints and distinct transport header configuration."""

    endpoints: dict[str, str]
    allow_hosts: frozenset[str]
    key_header: str
    fence_header: str
    credential_header: str
    refusals: dict[str, JsonObject] = Field(default_factory=dict)


class Database(Options):
    """Require both database identities and fixed statement text by operation."""

    statements: dict[str, str]
    store_database: str
    target_database: str


class Functions(Options):
    """Map supported operations to installed callable names only."""

    operations: dict[str, str]


class Remote(Options):
    """Require installed session configuration and positive listing bounds."""

    names: dict[str, str]
    connector: str
    byte_limit: int = Field(gt=0)
    page_limit: int = Field(gt=0)


def _registered(group: str, name: str) -> object:
    items = list(entry_points(group=group, name=name))
    if len(items) != 1:
        raise ConfigurationError("Choose one installed operation.")
    return items[0].load()


class Factory:
    """Expose the manifest and translate invalid installation data to ConfigurationError."""

    def __init__(
        self, name: Literal["http", "sql", "python", "mcp"], options: type[Options]
    ) -> None:
        self.options = options
        self.manifest = PluginManifest(
            name=name,
            version=version("eaief"),
            port="Tool",
            capabilities=("submit", "status", "readback", "cancel", "compensate"),
            configuration_schema=options.model_json_schema(),
        )

    def __call__(self, config: Mapping[str, JsonValue]) -> BoundTool:
        try:
            settings = self.options.model_validate_json(canonical_json(dict(config)))
            cap = settings.descriptor
            if isinstance(settings, Functions):
                return PythonTool(
                    descriptor=cap,
                    operations={
                        name: value
                        for name, key in settings.operations.items()
                        if callable(value := _registered("eaief.tool_callables", key))
                    },
                )
            if isinstance(settings, Remote):
                session = _registered("eaief.tool_sessions", settings.connector)
                if callable(session):
                    return MCPTool(
                        descriptor=cap,
                        names=settings.names,
                        connect=session,
                        byte_limit=settings.byte_limit,
                        page_limit=settings.page_limit,
                    )
            if isinstance(settings, Web):
                return HTTPTool(
                    descriptor=cap,
                    endpoints=settings.endpoints,
                    refusals=settings.refusals,
                    allow_hosts=settings.allow_hosts,
                    key_header=settings.key_header,
                    fence_header=settings.fence_header,
                    credential_header=settings.credential_header,
                )
            if isinstance(settings, Database):
                return SQLTool(
                    descriptor=cap,
                    statements=settings.statements,
                    store_database=settings.store_database,
                    target_database=settings.target_database,
                )
        except ConfigurationError:
            raise
        except Exception:
            pass
        raise ConfigurationError("Review the installed tool configuration.")


http = Factory("http", Web)
sql = Factory("sql", Database)
python = Factory("python", Functions)
mcp = Factory("mcp", Remote)
