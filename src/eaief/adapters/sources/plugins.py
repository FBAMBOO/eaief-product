"""Installed source factories. Public options and trusted runtime bindings have separate lifetimes."""

from collections.abc import Callable, Mapping
from importlib.metadata import version
from typing import Generic, TypeVar

from pydantic import JsonValue

from eaief.kernel.errors import ConfigurationError
from eaief.kernel.plugins import PluginManifest
from eaief.ports import SourceConnector
from eaief.ports.source_runtime import SourceBinding

from .base import Options, SnapshotConnector
from .git import GitConnector, GitOptions
from .http import HTTPConnector, HTTPOptions
from .local import FileConnector, FileOptions, MemoryConnector, MemoryOptions
from .sql import SQLConnector, SQLOptions

OptionsType = TypeVar("OptionsType", bound=Options)


class Factory(Generic[OptionsType]):
    """Validate public configuration, then accept a source-scoped binding from the registry."""

    def __init__(
        self,
        name: str,
        options: type[OptionsType],
        connector: Callable[[OptionsType, SourceBinding], SourceConnector],
        *,
        archived_fetch: bool = False,
    ) -> None:
        self.archived_fetch = archived_fetch
        self.options = options
        self.connector = connector
        self.manifest = PluginManifest(
            name=name,
            version=version("eaief"),
            port="SourceConnector",
            capabilities=SnapshotConnector.operations,
            configuration_schema=options.model_json_schema(),
        )

    def __call__(
        self, config: Mapping[str, JsonValue]
    ) -> Callable[[SourceBinding], SourceConnector]:
        try:
            options = self.options.model_validate(dict(config))
        except Exception:
            pass
        else:
            return lambda binding: self.connector(options, binding)
        raise ConfigurationError("Invalid public source configuration.")


memory = Factory("memory", MemoryOptions, MemoryConnector, archived_fetch=True)
filesystem = Factory("filesystem", FileOptions, FileConnector, archived_fetch=True)
git = Factory("git", GitOptions, GitConnector, archived_fetch=True)
http = Factory("http", HTTPOptions, HTTPConnector, archived_fetch=True)
sql = Factory("sql", SQLOptions, SQLConnector, archived_fetch=True)
